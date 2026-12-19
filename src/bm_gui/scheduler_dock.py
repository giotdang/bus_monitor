"""Scheduler dock: pick a schedule table, run or switch it, send one-shot headers (master only)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bm_app.measurement import Measurement, NetworkRuntime, NetworkState
from bm_core.ldf.model import ScheduleDef
from bm_core.network import BusKind
from bm_core.scheduler import Scheduler, periodic_table
from bm_core.types import Role
from bm_gui.network_picker import NetworkPicker

REFRESH_MS = 200
JITTER_TARGET_US = 1000.0
_COLUMNS = ("#", "Frame", "ID", "Delay (ms)")
_CURRENT_BG = QBrush(QColor("#cfe8ff"))
_CURRENT_FG = QBrush(QColor("#0b2e52"))


class SchedulerDock(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runtime: NetworkRuntime | None = None
        self._tables: list[ScheduleDef] = []
        self._shown_current = -2

        self._table_box = QComboBox()
        self._run = QPushButton("Run")
        self._stop = QPushButton("Stop schedule")

        self._slots = QTableWidget(0, len(_COLUMNS))
        self._slots.setHorizontalHeaderLabels(_COLUMNS)
        self._slots.verticalHeader().setVisible(False)
        self._slots.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._slots.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._slots.horizontalHeader().setStretchLastSection(True)

        self._frame_id = QSpinBox()
        self._frame_id.setRange(0, 0x3F)
        self._frame_id.setDisplayIntegerBase(16)
        self._frame_id.setPrefix("0x")
        self._period = QDoubleSpinBox()
        self._period.setRange(1, 10_000)
        self._period.setValue(10)
        self._period.setSuffix(" ms")
        self._add_periodic = QPushButton("Add periodic table")
        self._send_once = QPushButton("Send once")

        self._jitter = QLabel("")
        self._jitter.setWordWrap(True)
        self._hint = QLabel("")
        self._hint.setWordWrap(True)

        top = QHBoxLayout()
        top.addWidget(QLabel("Table:"))
        top.addWidget(self._table_box, 1)
        top.addWidget(self._run)
        top.addWidget(self._stop)
        extra = QHBoxLayout()
        extra.addWidget(QLabel("Frame ID:"))
        extra.addWidget(self._frame_id)
        extra.addWidget(self._period)
        extra.addWidget(self._add_periodic)
        extra.addWidget(self._send_once)
        extra.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.network_picker = NetworkPicker(
            frozenset({BusKind.LIN}),
            "No LIN network in the configuration: add one in Network setup.",
        )
        self.network_picker.runtime_selected.connect(self.set_runtime)
        layout.addWidget(self.network_picker)
        layout.addLayout(top)
        layout.addWidget(self._slots, 1)
        layout.addLayout(extra)
        layout.addWidget(self._jitter)
        layout.addWidget(self._hint)

        self._table_box.currentIndexChanged.connect(self._on_table_selected)
        self._run.clicked.connect(self.run_selected)
        self._stop.clicked.connect(self.stop_schedule)
        self._add_periodic.clicked.connect(self.add_periodic)
        self._send_once.clicked.connect(self.send_once)

        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    # ------------------------------------------------------------ runtime

    def set_measurement(self, measurement: Measurement | None) -> None:
        """List the networks of ``measurement`` and show the one picked (the first by default)."""
        self.network_picker.set_measurement(measurement)

    def set_runtime(self, runtime: NetworkRuntime | None) -> None:
        """Show the schedule of a LIN network; anything else clears the dock."""
        if runtime is not None and runtime.scheduler is None:
            runtime = None
        self._runtime = runtime
        self._tables = []
        if runtime is not None and runtime.ldf is not None:
            self._tables = list(runtime.ldf.schedules.values())
        self._reload_tables()
        self.refresh()

    def _reload_tables(self, select: str | None = None) -> None:
        self._table_box.blockSignals(True)
        self._table_box.clear()
        for table in self._tables:
            self._table_box.addItem(table.name)
        if select is not None:
            self._table_box.setCurrentText(select)
        self._table_box.blockSignals(False)
        self._show_slots()

    def selected_table(self) -> ScheduleDef | None:
        index = self._table_box.currentIndex()
        return self._tables[index] if 0 <= index < len(self._tables) else None

    # ------------------------------------------------------------ actions

    def run_selected(self) -> None:
        table = self.selected_table()
        if table is not None and self._can_send():
            assert self._runtime is not None
            _scheduler(self._runtime).run(table)  # switches when already running
            self.refresh()

    def stop_schedule(self) -> None:
        if self._runtime is not None:
            _scheduler(self._runtime).stop()
            self.refresh()

    def add_periodic(self) -> None:
        table = periodic_table(self._frame_id.value(), self._period.value())
        self._tables = [t for t in self._tables if t.name != table.name] + [table]
        self._reload_tables(select=table.name)
        self.refresh()

    def send_once(self) -> None:
        if self._can_send():
            assert self._runtime is not None
            _scheduler(self._runtime).add_oneshot(self._frame_id.value())

    def _on_table_selected(self) -> None:
        self._show_slots()
        table = self.selected_table()
        if table is not None and self._runtime is not None and _scheduler(self._runtime).running:
            _scheduler(self._runtime).switch(table)  # takes effect at the end of the current slot

    # ------------------------------------------------------------ display

    def _show_slots(self) -> None:
        table = self.selected_table()
        self._slots.setRowCount(0)
        self._shown_current = -2
        if table is None:
            return
        ldf = self._runtime.ldf if self._runtime is not None else None
        self._slots.setRowCount(len(table.slots))
        for row, slot in enumerate(table.slots):
            name = slot.label
            if ldf is not None and slot.frame_id in ldf.frames:
                name = ldf.frames[slot.frame_id].name
            cells = (str(row), name, f"0x{slot.frame_id:02X}", f"{slot.delay_ms:g}")
            for col, text in enumerate(cells):
                self._slots.setItem(row, col, QTableWidgetItem(text))

    def _can_send(self) -> bool:
        runtime = self._runtime
        return (
            runtime is not None
            and runtime.state is NetworkState.RUNNING
            and _role(runtime) is Role.MASTER
        )

    def refresh(self) -> None:
        """Enable controls, highlight the slot being sent and show the jitter."""
        runtime = self._runtime
        can = self._can_send()
        running = bool(runtime is not None and _scheduler(runtime).running)
        self._run.setEnabled(can and self.selected_table() is not None)
        self._run.setText("Switch" if running else "Run")
        self._stop.setEnabled(running)
        self._send_once.setEnabled(can)
        if runtime is None:
            self._hint.setText("No network selected.")
        elif _role(runtime) is not Role.MASTER:
            self._hint.setText("The schedule runs only in the Master role.")
        elif not can:
            self._hint.setText("Press Start to enable the schedule.")
        elif not self._tables:
            self._hint.setText("No schedule table in the LDF: add a periodic table.")
        else:
            self._hint.setText("")
        self._highlight_current(runtime)
        self._show_jitter(runtime)

    def _highlight_current(self, runtime: NetworkRuntime | None) -> None:
        info = _scheduler(runtime).current if runtime is not None else None
        table = self.selected_table()
        current = -1
        if info is not None and table is not None and info.table == table.name:
            current = info.index
        if current == self._shown_current:
            return
        self._shown_current = current
        for row in range(self._slots.rowCount()):
            for col in range(self._slots.columnCount()):
                item = self._slots.item(row, col)
                if item is None:
                    continue
                on = row == current
                item.setBackground(_CURRENT_BG if on else QBrush(Qt.BrushStyle.NoBrush))
                item.setForeground(_CURRENT_FG if on else QBrush(Qt.BrushStyle.NoBrush))

    def _show_jitter(self, runtime: NetworkRuntime | None) -> None:
        summary = _scheduler(runtime).stats.summary() if runtime is not None else None
        if summary is None:
            self._jitter.setText("Jitter: no data yet")
            return
        worst = max(abs(summary.min_us), abs(summary.max_us))
        verdict = "OK" if worst <= JITTER_TARGET_US else "above target"
        self._jitter.setText(
            f"Jitter (ms): mean {summary.mean_us / 1000:+.2f}, p99 {summary.p99_us / 1000:.2f}, "
            f"max {summary.max_us / 1000:.2f} (target ±{JITTER_TARGET_US / 1000:g}) · {verdict} · "
            f"{summary.count:,} headers, {summary.resyncs} resync"
        )


def _scheduler(runtime: NetworkRuntime) -> Scheduler:
    assert runtime.scheduler is not None  # set_runtime only keeps LIN runtimes
    return runtime.scheduler


def _role(runtime: NetworkRuntime) -> Role:
    assert runtime.lin_config is not None  # set_runtime only keeps LIN runtimes
    return runtime.lin_config.role
