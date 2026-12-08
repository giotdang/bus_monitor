"""Connect dialog: scan hardware, pick a channel, role, baud rate, LIN version and LDF."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lin_app.connection import ConnectionRequest
from lin_app.registry import ScanResult, scan_channels
from lin_core.bus import ChannelInfo
from lin_core.types import LinVersion, Role

_COLUMNS = ("Backend", "Device / channel", "Roles", "State")
_ROLE_NAMES = {Role.MASTER: "Master", Role.SLAVE: "Slave"}


class ConnectDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, *, scan_on_open: bool = True) -> None:
        super().__init__(parent)
        self.setWindowTitle("Connect")
        self.resize(560, 420)
        self._channels: list[ChannelInfo] = []

        self._scan_button = QPushButton("Scan hardware")
        self._scan_label = QLabel("")
        top = QHBoxLayout()
        top.addWidget(self._scan_button)
        top.addWidget(self._scan_label, 1)

        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.verticalHeader().setVisible(False)

        self._role = QComboBox()
        self._baud = QSpinBox()
        self._baud.setRange(1000, 20000)
        self._baud.setValue(19200)
        self._baud.setSuffix(" bit/s")
        self._version = QComboBox()
        for version in LinVersion:
            self._version.addItem(version.value, version)
        self._version.setCurrentText(LinVersion.V2_2.value)
        self._ldf = QLineEdit()
        self._ldf.setPlaceholderText("Optional: LIN description file (.ldf)")
        browse = QPushButton("Browse…")
        ldf_row = QHBoxLayout()
        ldf_row.addWidget(self._ldf, 1)
        ldf_row.addWidget(browse)

        form = QFormLayout()
        form.addRow("Role", self._role)
        form.addRow("Baud rate", self._baud)
        form.addRow("LIN version", self._version)
        form.addRow("LDF", ldf_row)

        self._hint = QLabel(
            "Each LIN channel can be used by one application only. Close CANoe before connecting."
        )
        self._hint.setWordWrap(True)
        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel, Qt.Orientation.Horizontal
        )
        self._connect_button = self._buttons.addButton(
            "Connect", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self._connect_button.setEnabled(False)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self._table, 1)
        layout.addLayout(form)
        layout.addWidget(self._hint)
        layout.addWidget(self._buttons)

        self._scan_button.clicked.connect(self.scan)
        browse.clicked.connect(self._browse_ldf)
        self._table.itemSelectionChanged.connect(self._on_selection)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        if scan_on_open:
            self.scan()

    # ------------------------------------------------------------ scanning

    def scan(self) -> None:
        self.show_scan_result(scan_channels())

    def show_scan_result(self, result: ScanResult) -> None:
        self._channels = list(result.channels)
        self._table.setRowCount(len(self._channels))
        for row, channel in enumerate(self._channels):
            roles = " / ".join(_ROLE_NAMES[r] for r in channel.roles)
            state = "In use" if channel.in_use else "Free"
            for col, text in enumerate((channel.backend, channel.device, roles, state)):
                self._table.setItem(row, col, QTableWidgetItem(text))
        message = f"{len(self._channels)} channel(s) found"
        if result.errors:
            problems = "; ".join(f"{b}: {m}" for b, m in sorted(result.errors.items()))
            message += f" — scan problems: {problems}"
        self._scan_label.setText(message)
        free = [i for i, c in enumerate(self._channels) if not c.in_use]
        if free:
            self._table.selectRow(free[0])
        self._on_selection()

    # ------------------------------------------------------------ selection

    def selected_channel(self) -> ChannelInfo | None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._channels[rows[0].row()]

    def _on_selection(self) -> None:
        channel = self.selected_channel()
        self._role.clear()
        if channel is None:
            self._connect_button.setEnabled(False)
            return
        for role in channel.roles:
            self._role.addItem(_ROLE_NAMES[role], role)
        self._connect_button.setEnabled(not channel.in_use)

    def _browse_ldf(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select LDF", "", "LIN description files (*.ldf);;All files (*)"
        )
        if path:
            self._ldf.setText(path)

    # ------------------------------------------------------------ result

    def request(self) -> ConnectionRequest | None:
        channel = self.selected_channel()
        if channel is None:
            return None
        text = self._ldf.text().strip()
        return ConnectionRequest(
            channel=channel,
            role=self._role.currentData(),
            baudrate=self._baud.value(),
            version=self._version.currentData(),
            ldf_path=Path(text) if text else None,
        )
