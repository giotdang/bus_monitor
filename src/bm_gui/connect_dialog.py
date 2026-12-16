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

from bm_app.connection import ConnectionRequest
from bm_app.registry import ScanResult, scan_channels
from bm_app.settings import MAX_BAUDRATE, MIN_BAUDRATE, ConnectSettings
from bm_core.bus import ChannelInfo
from bm_core.network import BusKind
from bm_core.types import LinVersion, Role

_COLUMNS = ("Backend", "Device / channel", "Roles", "State")
_ROLE_NAMES = {Role.MASTER: "Master", Role.SLAVE: "Slave"}


class ConnectDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        scan_on_open: bool = True,
        settings: ConnectSettings | None = None,
        connected: ChannelInfo | None = None,
    ) -> None:
        """``settings``: last choices to start from. ``connected``: the channel this app
        is connected to now (shown as such; picking it again reconnects)."""
        super().__init__(parent)
        self.setWindowTitle("Connect")
        self.resize(560, 420)
        self._channels: list[ChannelInfo] = []
        self._settings = settings or ConnectSettings()
        self._connected = connected
        self._preferred_role = self._settings.role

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
        self._baud.setRange(MIN_BAUDRATE, MAX_BAUDRATE)
        self._baud.setValue(self._settings.baudrate)
        self._baud.setSuffix(" bit/s")
        self._version = QComboBox()
        for version in LinVersion:
            self._version.addItem(version.value, version)
        self._version.setCurrentText(self._settings.version.value)
        self._ldf = QLineEdit(self._settings.ldf_path)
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
        self._role.activated.connect(self._on_role_chosen)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        if scan_on_open:
            self.scan()

    # ------------------------------------------------------------ scanning

    def scan(self) -> None:
        self.show_scan_result(scan_channels())

    def show_scan_result(self, result: ScanResult) -> None:
        # one LIN network until the Network setup dialog (phase 4): CAN channels are not offered
        self._channels = [c for c in result.channels if BusKind.LIN in c.bus_kinds]
        self._table.setRowCount(len(self._channels))
        for row, channel in enumerate(self._channels):
            roles = " / ".join(_ROLE_NAMES[r] for r in channel.roles)
            state = self._state_text(channel)
            for col, text in enumerate((channel.backend, channel.device, roles, state)):
                self._table.setItem(row, col, QTableWidgetItem(text))
        message = f"{len(self._channels)} channel(s) found"
        if result.errors:
            problems = "; ".join(f"{b}: {m}" for b, m in sorted(result.errors.items()))
            message += f" — scan problems: {problems}"
        self._scan_label.setText(message)
        initial = self._initial_row()
        if initial is not None:
            self._table.selectRow(initial)
        self._on_selection()

    def _is_connected(self, channel: ChannelInfo) -> bool:
        current = self._connected
        return current is not None and (current.backend, current.channel_id) == (
            channel.backend,
            channel.channel_id,
        )

    def _state_text(self, channel: ChannelInfo) -> str:
        if self._is_connected(channel):
            return "Connected (this app)"
        if channel.in_use:
            return "In use"
        if channel.active:
            return "Active on bus"
        return "Free"

    def _initial_row(self) -> int | None:
        """The channel used last time if it is still there, else the first usable one."""
        wanted = (self._settings.backend, self._settings.channel_id)
        usable = [i for i, c in enumerate(self._channels) if not c.in_use]
        for i in usable:
            if (self._channels[i].backend, self._channels[i].channel_id) == wanted:
                return i
        return usable[0] if usable else None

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
        for index in range(self._role.count()):
            if self._role.itemData(index) is self._preferred_role:
                self._role.setCurrentIndex(index)
        self._connect_button.setEnabled(not channel.in_use)

    def _on_role_chosen(self, index: int) -> None:
        role = self._role.itemData(index)
        if role is not None:
            self._preferred_role = role

    def _browse_ldf(self) -> None:
        start = str(Path(self._ldf.text().strip()).parent) if self._ldf.text().strip() else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Select LDF", start, "LIN description files (*.ldf);;All files (*)"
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
