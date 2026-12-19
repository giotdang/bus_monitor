"""CAN Send dock: send CAN frames once or on a cycle, by hand or by DBC signal (CTX-01…08).

The dock is a view on one :class:`~bm_app.can_send.CanSendTable` per CAN network;
the tables hold the rows, so they survive a Stop and a rebuild of the runtimes.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bm_app.can_send import CanSendTable, SendRowError
from bm_app.measurement import Measurement, MeasurementState, NetworkRuntime, NetworkState
from bm_core.config import CanSendRow
from bm_core.network import BusKind, CanParams
from bm_core.types import CAN_FD_LENGTHS, MAX_CAN_DATA_LENGTH
from bm_gui.network_picker import NetworkPicker
from bm_gui.responder_dock import parse_value

REFRESH_MS = 200
_COLUMNS = ("", "On", "Name", "ID", "Ext", "FD", "BRS", "Len", "Data", "Cycle (ms)")
_WIDTHS = (60, 36, 150, 90, 40, 40, 40, 50, 300, 90)
_NO_NETWORK = "No CAN network. Add one in Network setup…"
_LISTEN_ONLY = "Listen only: this network never sends. Turn it off in Network setup…"
_STOPPED = "Start the measurement to send frames (F9)."


class CanSendDock(QWidget):
    COL_SEND, COL_ON, COL_NAME, COL_ID = 0, 1, 2, 3
    COL_EXT, COL_FD, COL_BRS, COL_LEN, COL_DATA, COL_CYCLE = 4, 5, 6, 7, 8, 9

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tables: dict[int, CanSendTable] = {}
        self._measurement: Measurement | None = None
        self._runtime: NetworkRuntime | None = None
        self._busy = False
        self._error = ""  # last complaint; survives a refresh until something works
        self._shown_state: MeasurementState | None = None

        self.picker = NetworkPicker(frozenset({BusKind.CAN}), _NO_NETWORK)
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        for column, width in enumerate(_WIDTHS):
            self.table.setColumnWidth(column, width)
        self.table.horizontalHeader().setSectionResizeMode(
            self.COL_DATA, QHeaderView.ResizeMode.Stretch
        )

        self.signals_table = QTableWidget(0, 3)
        self.signals_table.setHorizontalHeaderLabels(("Signal", "Value (edit)", "Raw"))
        self.signals_table.verticalHeader().setVisible(False)
        self.signals_table.horizontalHeader().setStretchLastSection(True)
        self.signals_table.setColumnWidth(0, 160)
        self.signals_table.setColumnWidth(1, 160)

        self.add_button = QPushButton("Add row")
        self.remove_button = QPushButton("Remove")
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #b00020;")

        buttons = QHBoxLayout()
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.picker)
        layout.addWidget(self.table, 2)
        layout.addLayout(buttons)
        layout.addWidget(self.signals_table, 1)
        layout.addWidget(self.hint)

        self.picker.runtime_selected.connect(self._on_network_changed)
        self.add_button.clicked.connect(self.add_row)
        self.remove_button.clicked.connect(self.remove_selected)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._show_signals)
        self.signals_table.itemChanged.connect(self._on_signal_edited)

        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        self._update_enabled()

    # ------------------------------------------------------------ configuration

    def set_config(self, can_send: Mapping[int, tuple[CanSendRow, ...]]) -> None:
        """Replace every row from a configuration (Open, or Network setup changed)."""
        for table in self._tables.values():
            table.bind(None)
        self._tables = {}
        refused: list[str] = []
        for nid, rows in can_send.items():
            try:
                self._tables[nid] = CanSendTable(rows)
            except SendRowError as exc:  # a hand-edited file, or one from a later version
                self._tables[nid] = CanSendTable()
                refused.append(f"network {nid}: {exc}")
        if refused:
            self._fail("CAN Send rows dropped — " + "; ".join(refused))
        self._bind_all()
        self.refresh()

    def config_rows(self) -> dict[int, tuple[CanSendRow, ...]]:
        """What to save under ``MeasurementConfig.can_send`` (CTX-08)."""
        return {
            nid: table.config_rows() for nid, table in self._tables.items() if table.config_rows()
        }

    def current_table(self) -> CanSendTable | None:
        """The rows of the network on screen; a network with none yet gets an empty table."""
        runtime = self._runtime
        if runtime is None:
            return None
        table = self._tables.get(runtime.id)
        if table is None:
            table = CanSendTable()
            table.bind(runtime)
            self._tables[runtime.id] = table
        return table

    # ------------------------------------------------------------ measurement

    def set_measurement(self, measurement: Measurement | None) -> None:
        self._measurement = measurement
        self.picker.set_measurement(measurement)  # emits runtime_selected
        self._bind_all()
        self.refresh()

    def _on_network_changed(self, runtime: object) -> None:
        self._runtime = runtime if isinstance(runtime, NetworkRuntime) else None
        self.refresh()

    def rebind(self) -> None:
        """Point every table at the current runtimes again (after Start or Stop)."""
        self._bind_all()
        self.refresh()

    def _bind_all(self) -> None:
        """Every network's rows follow its own runtime, not only the one on screen."""
        measurement = self._measurement
        for nid, table in self._tables.items():
            runtime = None if measurement is None else measurement.networks.get(nid)
            table.bind(runtime)

    # ------------------------------------------------------------ state

    def _listen_only(self) -> bool:
        runtime = self._runtime
        if runtime is None:
            return False
        params = runtime.definition.params
        return isinstance(params, CanParams) and params.listen_only

    def _can_send_now(self) -> bool:
        return (
            self._runtime is not None
            and self._runtime.state is NetworkState.RUNNING
            and not self._listen_only()
        )

    def _update_enabled(self) -> None:
        editable = self._runtime is not None and not self._listen_only()
        for widget in (self.table, self.signals_table, self.add_button, self.remove_button):
            widget.setEnabled(editable)
        if self._error:
            self.hint.setText(self._error)
        elif self._runtime is None:
            self.hint.setText("")
        elif self._listen_only():
            self.hint.setText(_LISTEN_ONLY)
        elif not self._can_send_now():
            self.hint.setText(_STOPPED)
        else:
            self.hint.setText("")

    def _fail(self, message: str) -> None:
        self._error = message
        self.hint.setText(message)

    def _clear_error(self) -> None:
        self._error = ""

    # ------------------------------------------------------------ table

    def refresh(self) -> None:
        """Rebuild the row table from the current network's CanSendTable."""
        table = self.current_table()
        if table is not None:
            table.sync_from_sender()  # a row the sender switched off after a failed send
        selected = self.table.currentRow()
        self._busy = True
        self.table.setRowCount(0)
        if table is not None:
            rows = table.rows
            self.table.setRowCount(len(rows))
            fd_ok = self._fd_capable()
            for index, row in enumerate(rows):
                self._fill_row(index, row, fd_ok)
        self._busy = False
        if table is not None and 0 <= selected < self.table.rowCount():
            self.table.selectRow(selected)
        self._update_enabled()
        self._show_errors()
        self._show_signals()

    def _fd_capable(self) -> bool:
        runtime = self._runtime
        params = None if runtime is None else runtime.definition.params
        return isinstance(params, CanParams) and params.fd

    def _fill_row(self, index: int, row: CanSendRow, fd_ok: bool) -> None:
        button = QPushButton("Send")
        button.setToolTip("Send this frame once (CTX-03)")
        button.clicked.connect(lambda _checked=False, i=index: self.send_row(i))
        button.setEnabled(self._can_send_now())
        self.table.setCellWidget(index, self.COL_SEND, button)

        on = QTableWidgetItem("")
        on.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
        on.setCheckState(Qt.CheckState.Checked if row.enabled else Qt.CheckState.Unchecked)
        self.table.setItem(index, self.COL_ON, on)

        self.table.setItem(index, self.COL_NAME, QTableWidgetItem(row.name))
        self.table.setItem(index, self.COL_ID, QTableWidgetItem(f"0x{row.can_id:X}"))
        for column, value, editable in (
            (self.COL_EXT, row.extended, True),
            (self.COL_FD, row.fd, fd_ok or row.fd),
            (self.COL_BRS, row.brs, fd_ok and row.fd),
        ):
            item = QTableWidgetItem("")
            flags = Qt.ItemFlag.ItemIsEnabled
            if editable:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            item.setFlags(flags)
            item.setCheckState(Qt.CheckState.Checked if value else Qt.CheckState.Unchecked)
            self.table.setItem(index, column, item)

        length = QTableWidgetItem(str(len(row.data)))
        length.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.table.setItem(index, self.COL_LEN, length)
        self.table.setItem(index, self.COL_DATA, QTableWidgetItem(row.data.hex(" ").upper()))
        self.table.setItem(index, self.COL_CYCLE, QTableWidgetItem(str(row.cycle_ms)))

    def _show_errors(self) -> None:
        table = self.current_table()
        if table is None:
            return
        errors = table.errors()
        if errors and not self._error:
            index = min(errors)
            self._fail(f"row {index + 1}: {errors[index]}")

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        table = self.current_table()
        if self._busy or table is None:
            return
        index, column = item.row(), item.column()
        row = table.rows[index]
        try:
            if column == self.COL_ON:
                table.set_enabled(index, item.checkState() is Qt.CheckState.Checked)
            elif column == self.COL_NAME:
                table.apply_frame_name(index, item.text().strip())
            elif column == self.COL_ID:
                table.replace(index, dataclasses.replace(row, can_id=_parse_id(item.text())))
            elif column == self.COL_EXT:
                table.replace(index, dataclasses.replace(row, extended=_checked(item)))
            elif column == self.COL_FD:
                table.replace(index, dataclasses.replace(row, fd=_checked(item)))
            elif column == self.COL_BRS:
                table.replace(index, dataclasses.replace(row, brs=_checked(item)))
            elif column == self.COL_DATA:
                data = _parse_can_data(item.text(), fd=row.fd)
                table.replace(index, dataclasses.replace(row, data=data))
            elif column == self.COL_CYCLE:
                table.replace(index, dataclasses.replace(row, cycle_ms=_parse_cycle(item.text())))
            else:
                return
        except (SendRowError, ValueError) as exc:
            self._fail(str(exc))
            self.refresh()
            return
        self._clear_error()
        self.refresh()

    # ------------------------------------------------------------ actions

    def selected_index(self) -> int | None:
        table = self.current_table()
        index = self.table.currentRow()
        if table is None or not 0 <= index < len(table.rows):
            return None
        return index

    def add_row(self) -> None:
        table = self.current_table()
        if table is None:
            return
        table.add()
        self.refresh()
        self.table.selectRow(len(table.rows) - 1)

    def remove_selected(self) -> None:
        table = self.current_table()
        index = self.selected_index()
        if table is None or index is None:
            return
        table.remove(index)
        self.refresh()

    def send_row(self, index: int) -> None:
        table = self.current_table()
        if table is None:
            return
        try:
            table.send_once(index)
        except SendRowError as exc:
            self._fail(str(exc))
            return
        self._clear_error()
        self._update_enabled()
        self._show_errors()

    def send_selected(self) -> None:
        index = self.selected_index()
        if index is not None:
            self.send_row(index)

    # ------------------------------------------------------------ signals

    def _show_signals(self) -> None:
        table = self.current_table()
        index = self.selected_index()
        self._busy = True
        self.signals_table.setRowCount(0)
        if table is not None and index is not None:
            signals = table.signals(index)
            self.signals_table.setRowCount(len(signals))
            for row, signal in enumerate(signals):
                name = QTableWidgetItem(signal.name)
                name.setFlags(Qt.ItemFlag.ItemIsEnabled)
                raw_text = (
                    signal.raw.hex(" ").upper()
                    if isinstance(signal.raw, bytes)
                    else f"0x{signal.raw:X}"
                )
                raw = QTableWidgetItem(raw_text)
                raw.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.signals_table.setItem(row, 0, name)
                self.signals_table.setItem(row, 1, QTableWidgetItem(signal.display))
                self.signals_table.setItem(row, 2, raw)
        self._busy = False

    def _on_signal_edited(self, item: QTableWidgetItem) -> None:
        table = self.current_table()
        index = self.selected_index()
        if self._busy or table is None or index is None or item.column() != 1:
            return
        name_item = self.signals_table.item(item.row(), 0)
        if name_item is None:
            return
        try:
            table.set_signal(index, name_item.text(), parse_value(item.text()))
        except SendRowError as exc:
            self._fail(str(exc))
            self.refresh()
            return
        self._clear_error()
        self.refresh()

    # ------------------------------------------------------------ polling

    def _poll(self) -> None:
        """Pick up rows the cyclic sender switched off, and Start/Stop of the measurement."""
        changed = any([table.sync_from_sender() for table in self._tables.values()])
        state = None if self._measurement is None else self._measurement.state
        if changed or state is not self._shown_state:
            self._shown_state = state
            self.refresh()


def _checked(item: QTableWidgetItem) -> bool:
    return item.checkState() is Qt.CheckState.Checked


def _parse_id(text: str) -> int:
    """CAN ids are hex here, with or without 0x (the column shows them as 0x…)."""
    value = text.strip().lower().removeprefix("0x")
    try:
        return int(value, 16)
    except ValueError:
        raise ValueError(f"not a hex CAN id: {text!r}") from None


def _parse_can_data(text: str, *, fd: bool) -> bytes:
    """Hex bytes of a CAN payload: 0..8 bytes, or an FD length (CTX-07)."""
    try:
        data = bytes.fromhex(text.replace(",", " ").strip())
    except ValueError:
        raise ValueError(f"not hex bytes: {text!r}") from None
    if fd:
        if len(data) not in CAN_FD_LENGTHS:
            raise ValueError(
                f"CAN FD length must be one of {', '.join(str(n) for n in CAN_FD_LENGTHS)}, "
                f"got {len(data)}"
            )
    elif len(data) > MAX_CAN_DATA_LENGTH:
        raise ValueError(f"classic CAN data is at most 8 bytes, got {len(data)}")
    return data


def _parse_cycle(text: str) -> int:
    try:
        return int(text.strip() or "0")
    except ValueError:
        raise ValueError(f"cycle must be a whole number of ms, got {text!r}") from None
