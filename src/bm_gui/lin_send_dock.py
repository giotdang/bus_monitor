"""LIN Send dock: the frames this application puts on a LIN bus (TX-02..07).

It answers the headers of the nodes it simulates — the master's own frames when the
app is the master, and any simulated slave — so editing a signal here is how a LIN
frame is transmitted. Named to match the CAN Send dock; the responder underneath is
still :class:`~bm_core.responder.SlaveResponder`.

Works before the bus is opened (applied on Start) and while it runs.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bm_app.measurement import Measurement, NetworkRuntime
from bm_app.trace_presenter import summarize
from bm_core.bus import BusError
from bm_core.codec import initial_data
from bm_core.ldf.model import SignalDef
from bm_core.network import BusKind
from bm_core.responder import ResponseState, SlaveResponder
from bm_core.types import MAX_DATA_LENGTH, Fault
from bm_gui.network_picker import NetworkPicker

_COLUMNS = ("On", "ID", "Frame", "Node", "Data", "Fault", "Decoded")
_COL_ON, _COL_ID, _COL_FRAME, _COL_NODE, _COL_DATA, _COL_FAULT, _COL_DECODED = range(7)
_FAULTS: tuple[tuple[str, Fault | None], ...] = (
    ("None", None),
    ("No response", Fault.NO_RESPONSE),
    ("Bad checksum", Fault.WRONG_CHECKSUM),
)
_ERRORS = (ValueError, KeyError, TypeError, RuntimeError, BusError)


def parse_hex_bytes(text: str) -> bytes:
    """``"4A 55 93"`` or ``"4A5593"`` -> bytes; 1..8 bytes."""
    cleaned = text.replace(" ", "").replace("0x", "").replace(",", "")
    data = bytes.fromhex(cleaned)
    if not 1 <= len(data) <= MAX_DATA_LENGTH:
        raise ValueError(f"a response has 1 to {MAX_DATA_LENGTH} bytes")
    return data


def parse_value(text: str) -> int | float | str:
    """Signal value typed by the user: a number, else a logical value name."""
    text = text.strip()
    try:
        return int(text, 0)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


class LinSendDock(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runtime: NetworkRuntime | None = None
        self._busy = False  # ignore item signals while we fill the tables

        self._nodes = QListWidget()
        self._nodes.setMaximumWidth(190)
        self._nodes_label = QLabel("Simulated nodes")

        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.verticalHeader().setVisible(False)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((40, 55, 150, 120, 190, 110, 300)):
            self._table.setColumnWidth(column, width)

        self._signals = QTableWidget(0, 3)
        self._signals.setHorizontalHeaderLabels(("Signal", "Value (edit)", "Raw"))
        self._signals.verticalHeader().setVisible(False)
        self._signals.horizontalHeader().setStretchLastSection(True)
        self._signals.setColumnWidth(0, 160)
        self._signals.setColumnWidth(1, 160)

        self._add_id = QSpinBox()
        self._add_id.setRange(0, 0x3F)
        self._add_id.setDisplayIntegerBase(16)
        self._add_id.setPrefix("0x")
        self._add_button = QPushButton("Add response")
        self._remove_button = QPushButton("Remove")
        self._enable_all = QCheckBox("Answer enabled")
        self._enable_all.setVisible(False)
        self._hint = QLabel("No network selected.")
        self._hint.setWordWrap(True)

        left = QVBoxLayout()
        left.addWidget(self._nodes_label)
        left.addWidget(self._nodes, 1)
        buttons = QHBoxLayout()
        buttons.addWidget(QLabel("Frame ID:"))
        buttons.addWidget(self._add_id)
        buttons.addWidget(self._add_button)
        buttons.addWidget(self._remove_button)
        buttons.addStretch(1)
        right = QVBoxLayout()
        right.addWidget(self._table, 2)
        right.addLayout(buttons)
        right.addWidget(self._signals, 1)
        right.addWidget(self._hint)
        left_widget, right_widget = QWidget(), QWidget()
        left_widget.setLayout(left)
        right_widget.setLayout(right)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.network_picker = NetworkPicker(
            frozenset({BusKind.LIN}),
            "No LIN network in the configuration: add one in Network setup.",
        )
        self.network_picker.runtime_selected.connect(self.set_runtime)
        layout.addWidget(self.network_picker)
        layout.addWidget(splitter)

        self._nodes.itemChanged.connect(self._on_nodes_changed)
        self._table.itemChanged.connect(self._on_table_item_changed)
        self._table.itemSelectionChanged.connect(self._show_signals)
        self._signals.itemChanged.connect(self._on_signal_edited)
        self._add_button.clicked.connect(self.add_response)
        self._remove_button.clicked.connect(self.remove_selected)
        self._update_enabled()

    # ------------------------------------------------------------ runtime

    def set_measurement(self, measurement: Measurement | None) -> None:
        """List the networks of ``measurement`` and show the one picked (the first by default)."""
        self.network_picker.set_measurement(measurement)

    def set_runtime(self, runtime: NetworkRuntime | None) -> None:
        """Show the responder of a LIN network; anything else clears the dock."""
        if runtime is not None and runtime.responder is None:
            runtime = None
        self._runtime = runtime
        self._fill_nodes()
        self.refresh()

    def _responder(self) -> SlaveResponder | None:
        return self._runtime.responder if self._runtime is not None else None

    def _update_enabled(self) -> None:
        on = self._runtime is not None
        for widget in (
            self._table,
            self._signals,
            self._add_button,
            self._remove_button,
            self._add_id,
        ):
            widget.setEnabled(on)
        self._nodes.setEnabled(on and self._runtime is not None and self._runtime.ldf is not None)
        self._hint.setText("" if on else "No network selected.")

    def _fill_nodes(self) -> None:
        self._busy = True
        self._nodes.clear()
        runtime = self._runtime
        if runtime is not None and runtime.ldf is not None and runtime.responder is not None:
            active = runtime.responder.simulated_nodes
            for name in runtime.ldf.node_names:
                item = QListWidgetItem(name)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked if name in active else Qt.CheckState.Unchecked
                )
                self._nodes.addItem(item)
        self._busy = False
        self._update_enabled()

    # ------------------------------------------------------------ table

    def refresh(self) -> None:
        """Rebuild the response table from the responder."""
        responder = self._responder()
        selected = self.selected_frame_id()
        self._busy = True
        self._table.setRowCount(0)
        if responder is not None:
            states = responder.states()
            self._table.setRowCount(len(states))
            for row, state in enumerate(states):
                self._fill_row(row, state)
            if selected is not None:
                for row, state in enumerate(states):
                    if state.frame_id == selected:
                        self._table.selectRow(row)
        self._busy = False
        self._show_signals()

    def _fill_row(self, row: int, state: ResponseState) -> None:
        ldf = self._runtime.ldf if self._runtime is not None else None
        name = ldf.frames[state.frame_id].name if ldf and state.frame_id in ldf.frames else ""
        decoded = ""
        responder = self._responder()
        if responder is not None:
            decoded = summarize(responder.decoded(state.frame_id))
        on = QTableWidgetItem()
        on.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
        on.setCheckState(Qt.CheckState.Checked if state.enabled else Qt.CheckState.Unchecked)
        self._table.setItem(row, _COL_ON, on)
        for col, text in (
            (_COL_ID, f"0x{state.frame_id:02X}"),
            (_COL_FRAME, name),
            (_COL_NODE, state.simulated_node or ""),
            (_COL_DECODED, decoded),
        ):
            item = QTableWidgetItem(text)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self._table.setItem(row, col, item)
        data = QTableWidgetItem(state.data.hex(" ").upper())
        data.setFlags(data.flags() | Qt.ItemFlag.ItemIsEditable)
        self._table.setItem(row, _COL_DATA, data)
        combo = QComboBox()
        for label, _fault in _FAULTS:
            combo.addItem(label)
        combo.setCurrentIndex(next(i for i, (_l, f) in enumerate(_FAULTS) if f is state.fault))
        combo.currentIndexChanged.connect(
            lambda index, fid=state.frame_id: self._on_fault_changed(fid, index)
        )
        self._table.setCellWidget(row, _COL_FAULT, combo)

    def selected_frame_id(self) -> int | None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self._table.item(rows[0].row(), _COL_ID)
        return int(item.text(), 16) if item is not None else None

    def _frame_id_of_row(self, row: int) -> int | None:
        """None while the row is still being filled (it has no ID cell yet)."""
        item = self._table.item(row, _COL_ID)
        if item is None or not item.text():
            return None
        return int(item.text(), 16)

    def _fail(self, message: str) -> None:
        self._hint.setText(message)
        self.refresh()  # put the table back to what the responder really holds

    # ------------------------------------------------------------ edits

    def _on_nodes_changed(self, _item: QListWidgetItem) -> None:
        responder = self._responder()
        if self._busy or responder is None:
            return
        chosen = [
            self._nodes.item(i).text()
            for i in range(self._nodes.count())
            if self._nodes.item(i).checkState() == Qt.CheckState.Checked
        ]
        try:
            responder.simulate_nodes(chosen)
        except _ERRORS as exc:
            self._fill_nodes()
            self._fail(str(exc))
            return
        self._hint.setText("")
        self.refresh()

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        responder = self._responder()
        if self._busy or responder is None:
            return
        frame_id = self._frame_id_of_row(item.row())
        if frame_id is None:
            return
        try:
            if item.column() == _COL_ON:
                responder.enable(frame_id, item.checkState() == Qt.CheckState.Checked)
            elif item.column() == _COL_DATA:
                state = responder.state(frame_id)
                responder.set_raw(
                    frame_id, parse_hex_bytes(item.text()), state.checksum if state else None
                )
            else:
                return
        except _ERRORS as exc:
            self._fail(f"0x{frame_id:02X}: {exc}")
            return
        self._hint.setText("")
        self.refresh()

    def _on_fault_changed(self, frame_id: int, index: int) -> None:
        responder = self._responder()
        if self._busy or responder is None:
            return
        try:
            responder.inject_fault(frame_id, _FAULTS[index][1])
        except _ERRORS as exc:
            self._fail(str(exc))

    def add_response(self) -> None:
        responder = self._responder()
        if responder is None:
            return
        frame_id = self._add_id.value()
        ldf = self._runtime.ldf if self._runtime is not None else None
        try:
            if ldf is not None and frame_id in ldf.frames:
                responder.set_raw(frame_id, initial_data(ldf.frames[frame_id]))
            else:
                responder.set_raw(frame_id, bytes(8))
        except _ERRORS as exc:
            self._fail(str(exc))
            return
        self._hint.setText("")
        self.refresh()
        row = next(
            (r for r in range(self._table.rowCount()) if self._frame_id_of_row(r) == frame_id), None
        )
        if row is not None:
            self._table.selectRow(row)

    def remove_selected(self) -> None:
        responder = self._responder()
        frame_id = self.selected_frame_id()
        if responder is None or frame_id is None:
            return
        responder.remove(frame_id)
        self.refresh()

    # ------------------------------------------------------------ signals of the selected row

    def _show_signals(self) -> None:
        responder = self._responder()
        frame_id = self.selected_frame_id()
        self._busy = True
        self._signals.setRowCount(0)
        if responder is not None and frame_id is not None:
            signals = responder.decoded(frame_id)
            self._signals.setRowCount(len(signals))
            for row, signal in enumerate(signals):
                name = QTableWidgetItem(signal.name)
                name.setFlags(Qt.ItemFlag.ItemIsEnabled)
                value = QTableWidgetItem(signal.display)
                raw_text = (
                    signal.raw.hex(" ").upper()
                    if isinstance(signal.raw, bytes)
                    else f"0x{signal.raw:02X}"
                )
                raw = QTableWidgetItem(raw_text)
                raw.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self._signals.setItem(row, 0, name)
                self._signals.setItem(row, 1, value)
                self._signals.setItem(row, 2, raw)
        self._busy = False

    def _on_signal_edited(self, item: QTableWidgetItem) -> None:
        responder = self._responder()
        frame_id = self.selected_frame_id()
        if self._busy or responder is None or frame_id is None or item.column() != 1:
            return
        name_item = self._signals.item(item.row(), 0)
        if name_item is None:
            return
        text = item.text()
        try:
            signal = responder_signal(self._runtime, frame_id, name_item.text())
            if signal is not None and signal.is_byte_array:
                value: int | float | str | bytes = bytes.fromhex(text.replace(" ", ""))
            else:
                value = parse_value(text)
            responder.set_signal(frame_id, name_item.text(), value)
        except _ERRORS as exc:
            self._fail(f"{name_item.text()}: {exc}")
            return
        self._hint.setText("")
        self.refresh()


def responder_signal(runtime: NetworkRuntime | None, frame_id: int, name: str) -> SignalDef | None:
    if runtime is None or runtime.ldf is None:
        return None
    return runtime.ldf.signals.get(name)
