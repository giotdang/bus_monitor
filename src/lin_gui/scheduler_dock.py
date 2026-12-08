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

from lin_app.session import Session, SessionState
from lin_core.ldf.model import ScheduleDef
from lin_core.scheduler import periodic_table
from lin_core.types import Role

REFRESH_MS = 200
JITTER_TARGET_US = 1000.0
_COLUMNS = ("#", "Frame", "ID", "Delay (ms)")
_CURRENT_BG = QBrush(QColor("#cfe8ff"))
_CURRENT_FG = QBrush(QColor("#0b2e52"))


class SchedulerDock(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session: Session | None = None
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

    # ------------------------------------------------------------ session

    def set_session(self, session: Session | None) -> None:
        self._session = session
        self._tables = []
        if session is not None and session.ldf is not None:
            self._tables = list(session.ldf.schedules.values())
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
            assert self._session is not None
            self._session.scheduler.run(table)  # switches when already running
            self.refresh()

    def stop_schedule(self) -> None:
        if self._session is not None:
            self._session.scheduler.stop()
            self.refresh()

    def add_periodic(self) -> None:
        table = periodic_table(self._frame_id.value(), self._period.value())
        self._tables = [t for t in self._tables if t.name != table.name] + [table]
        self._reload_tables(select=table.name)
        self.refresh()

    def send_once(self) -> None:
        if self._can_send():
            assert self._session is not None
            self._session.scheduler.add_oneshot(self._frame_id.value())

    def _on_table_selected(self) -> None:
        self._show_slots()
        table = self.selected_table()
        if table is not None and self._session is not None and self._session.scheduler.running:
            self._session.scheduler.switch(table)  # takes effect at the end of the current slot

    # ------------------------------------------------------------ display

    def _show_slots(self) -> None:
        table = self.selected_table()
        self._slots.setRowCount(0)
        self._shown_current = -2
        if table is None:
            return
        ldf = self._session.ldf if self._session is not None else None
        self._slots.setRowCount(len(table.slots))
        for row, slot in enumerate(table.slots):
            name = slot.label
            if ldf is not None and slot.frame_id in ldf.frames:
                name = ldf.frames[slot.frame_id].name
            cells = (str(row), name, f"0x{slot.frame_id:02X}", f"{slot.delay_ms:g}")
            for col, text in enumerate(cells):
                self._slots.setItem(row, col, QTableWidgetItem(text))

    def _can_send(self) -> bool:
        session = self._session
        return (
            session is not None
            and session.state is SessionState.RUNNING
            and session.config.role is Role.MASTER
        )

    def refresh(self) -> None:
        """Enable controls, highlight the slot being sent and show the jitter."""
        session = self._session
        can = self._can_send()
        running = bool(session is not None and session.scheduler.running)
        self._run.setEnabled(can and self.selected_table() is not None)
        self._run.setText("Switch" if running else "Run")
        self._stop.setEnabled(running)
        self._send_once.setEnabled(can)
        if session is None:
            self._hint.setText("Not connected.")
        elif session.config.role is not Role.MASTER:
            self._hint.setText("The schedule runs only in the Master role.")
        elif not can:
            self._hint.setText("Press Start to enable the schedule.")
        elif not self._tables:
            self._hint.setText("No schedule table in the LDF: add a periodic table.")
        else:
            self._hint.setText("")
        self._highlight_current(session)
        self._show_jitter(session)

    def _highlight_current(self, session: Session | None) -> None:
        info = session.scheduler.current if session is not None else None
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

    def _show_jitter(self, session: Session | None) -> None:
        summary = session.scheduler.stats.summary() if session is not None else None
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
