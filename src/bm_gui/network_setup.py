"""Network setup dialog: a CANoe-style tree of CAN and LIN networks.

Left: ``Networks > CAN Networks / LIN Networks > network > Channel, Databases > file``.
Right: the properties of the selected node. The rules live in
:class:`bm_app.network_editor.NetworkEditor`; this module only shows them.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import PurePath

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bm_app.network_editor import LOCKED_MESSAGE, EditorError, NetworkEditor
from bm_app.registry import ScanResult, scan_channels
from bm_app.settings import MAX_BAUDRATE, MIN_BAUDRATE
from bm_core.config import MeasurementConfig
from bm_core.db import DatabaseIssue
from bm_core.network import BusKind, CanParams, ChannelRef, LinParams, NetworkDef
from bm_core.types import LinVersion, Role

LOCKED_TEXT = f"{LOCKED_MESSAGE}. Databases can be changed now."
BITRATES = ("125000", "250000", "500000", "1000000")
DATA_BITRATES = ("1000000", "2000000", "4000000", "5000000", "8000000")
_KEY = Qt.ItemDataRole.UserRole  # (node kind, network id, path)
_FILE_FILTER = {BusKind.CAN: "CAN database (*.dbc)", BusKind.LIN: "LIN description (*.ldf)"}


class NetworkSetupDialog(QDialog):
    #: the user asked for the CAN Send rows of this network (id); the dialog closes with OK
    open_can_send = Signal(int)

    def __init__(
        self,
        config: MeasurementConfig,
        *,
        running: bool = False,
        scan: Callable[[], ScanResult] = scan_channels,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Network setup")
        self.resize(820, 520)
        self._editor = NetworkEditor(config, running=running)
        self._running = running
        self._scan_fn = scan
        self._scan = ScanResult()
        self._issues: dict[tuple[int, tuple[str, ...]], list[DatabaseIssue]] = {}
        self._current: tuple[str, int, str] = ("root", 0, "")
        #: networks whose files the user reloaded: the main window reloads them on OK
        self.reloaded: set[int] = set()
        self._loading = False  # True while widgets are filled from the config

        self.locked_label = QLabel(LOCKED_TEXT)
        self.locked_label.setWordWrap(True)
        self.locked_label.setVisible(running)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.currentItemChanged.connect(lambda *_: self._show_current())
        self.add_can_button = QPushButton("Add CAN")
        self.add_lin_button = QPushButton("Add LIN")
        self.add_can_button.clicked.connect(lambda: self.add_network(BusKind.CAN))
        self.add_lin_button.clicked.connect(lambda: self.add_network(BusKind.LIN))
        for button in (self.add_can_button, self.add_lin_button):
            button.setEnabled(not running)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.tree, 1)
        add_row = QHBoxLayout()
        add_row.addWidget(self.add_can_button)
        add_row.addWidget(self.add_lin_button)
        left_layout.addLayout(add_row)

        self.pages = QStackedWidget()
        self._empty_page = QLabel("Select a network, or add one with Add CAN / Add LIN.")
        self._empty_page.setWordWrap(True)
        self._empty_page.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.pages.addWidget(self._empty_page)
        self._network_page = self._build_network_page()
        self.pages.addWidget(self._network_page)
        self._channel_page = self._build_channel_page()
        self.pages.addWidget(self._channel_page)
        self._db_page = self._build_database_page()
        self.pages.addWidget(self._db_page)

        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(self.pages)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 500])

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)

        layout = QVBoxLayout(self)
        layout.addWidget(self.locked_label)
        layout.addWidget(splitter, 1)
        layout.addWidget(buttons)

        self.rescan()
        self._rebuild_tree()

    # ================================================================ pages

    def _build_network_page(self) -> QWidget:
        page = QWidget()
        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.textChanged.connect(self._rename)
        self.name_error = QLabel("")
        self.name_error.setStyleSheet("color: #c0392b")
        self.active_check = QCheckBox("Active (monitored when the measurement starts)")
        self.active_check.toggled.connect(self._set_active)
        form.addRow("Name", self.name_edit)
        form.addRow("", self.name_error)
        form.addRow("", self.active_check)

        self.lin_box = QGroupBox("LIN bus")
        lin_form = QFormLayout(self.lin_box)
        self.role_combo = QComboBox()
        self.role_combo.addItem("Master", Role.MASTER)
        self.role_combo.addItem("Slave / listener", Role.SLAVE)
        self.baud_spin = QSpinBox()
        self.baud_spin.setRange(MIN_BAUDRATE, MAX_BAUDRATE)
        self.baud_spin.setSuffix(" bit/s")
        self.version_combo = QComboBox()
        for version in LinVersion:
            self.version_combo.addItem(f"LIN {version.value}", version)
        lin_form.addRow("Role", self.role_combo)
        lin_form.addRow("Baud rate", self.baud_spin)
        lin_form.addRow("Version", self.version_combo)
        self.role_combo.currentIndexChanged.connect(self._params_changed)
        self.baud_spin.valueChanged.connect(self._params_changed)
        self.version_combo.currentIndexChanged.connect(self._params_changed)

        self.can_box = QGroupBox("CAN bus")
        can_form = QFormLayout(self.can_box)
        self.bitrate_combo = QComboBox()
        self.bitrate_combo.setEditable(True)
        self.bitrate_combo.addItems(BITRATES)
        self.fd_check = QCheckBox("CAN FD")
        self.data_bitrate_combo = QComboBox()
        self.data_bitrate_combo.setEditable(True)
        self.data_bitrate_combo.addItems(DATA_BITRATES)
        self.listen_only_check = QCheckBox("Listen only (never sends, no ACK)")
        can_form.addRow("Bitrate (bit/s)", self.bitrate_combo)
        can_form.addRow("", self.fd_check)
        can_form.addRow("Data bitrate (bit/s)", self.data_bitrate_combo)
        can_form.addRow("", self.listen_only_check)
        self.bitrate_combo.currentTextChanged.connect(self._params_changed)
        self.fd_check.toggled.connect(self._params_changed)
        self.data_bitrate_combo.currentTextChanged.connect(self._params_changed)
        self.listen_only_check.toggled.connect(self._params_changed)
        self.params_error = QLabel("")
        self.params_error.setStyleSheet("color: #c0392b")
        # CANoe's Interactive Generator lives in its own dock here (phase 5)
        self.send_frames_button = QPushButton("Send frames…")
        self.send_frames_button.setToolTip("Open the CAN Send dock for this network")
        self.send_frames_button.clicked.connect(self._send_frames_clicked)

        layout = QVBoxLayout(page)
        layout.addLayout(form)
        layout.addWidget(self.lin_box)
        layout.addWidget(self.can_box)
        layout.addWidget(self.params_error)
        layout.addWidget(self.send_frames_button)
        layout.addStretch(1)
        return page

    def _send_frames_clicked(self) -> None:
        part, nid, _ = self._current
        if part == "network" and nid:
            self.open_can_send.emit(nid)
            self.accept()

    def _build_channel_page(self) -> QWidget:
        page = QWidget()
        self.channel_combo = QComboBox()
        self.channel_combo.activated.connect(self._channel_activated)
        self.scan_button = QPushButton("Scan hardware")
        self.scan_button.clicked.connect(self._rescan_clicked)
        self.scan_label = QLabel("")
        self.scan_label.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.channel_combo, 1)
        row.addWidget(self.scan_button)
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Hardware channel"))
        layout.addLayout(row)
        layout.addWidget(self.scan_label)
        layout.addStretch(1)
        return page

    def _build_database_page(self) -> QWidget:
        page = QWidget()
        self.db_list = QListWidget()
        self.db_add_button = QPushButton("Add…")
        self.db_remove_button = QPushButton("Remove")
        self.db_up_button = QPushButton("Up")
        self.db_down_button = QPushButton("Down")
        self.db_reload_button = QPushButton("Reload")
        self.db_add_button.clicked.connect(self._add_databases)
        self.db_remove_button.clicked.connect(self._remove_selected_database)
        self.db_up_button.clicked.connect(lambda: self._move_database(-1))
        self.db_down_button.clicked.connect(lambda: self._move_database(1))
        self.db_reload_button.clicked.connect(self._reload_databases)
        column = QVBoxLayout()
        for button in (
            self.db_add_button,
            self.db_remove_button,
            self.db_up_button,
            self.db_down_button,
            self.db_reload_button,
        ):
            column.addWidget(button)
        column.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self.db_list, 1)
        row.addLayout(column)
        self.db_issues_label = QLabel("")
        self.db_issues_label.setWordWrap(True)
        self.db_issues_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Database files (the first file wins when IDs repeat)"))
        layout.addLayout(row, 1)
        layout.addWidget(self.db_issues_label)
        return page

    # ================================================================ public API

    def result_config(self) -> MeasurementConfig:
        return self._editor.config

    def add_network(self, kind: BusKind) -> int:
        ok, nid = self._try(lambda: self._editor.add(kind))
        if not ok or nid is None:
            return 0
        self._rebuild_tree()
        self.select_node(nid)
        return nid

    def select_node(self, network_id: int, part: str = "network") -> None:
        item = self._find(part, network_id)
        if item is not None:
            self.tree.setCurrentItem(item)

    def choose_channel(self, ref: ChannelRef | None) -> None:
        nid = self._current[1]
        if self._try(lambda: self._editor.set_channel(nid, ref))[0]:
            self._rebuild_tree()

    def channel_index(self, ref: ChannelRef | None) -> int:
        """Row of ``ref`` in the channel combo (findData compares Python objects by identity)."""
        for i in range(self.channel_combo.count()):
            if self.channel_combo.itemData(i) == ref:
                return i
        return -1

    def remove_selected(self) -> None:
        kind, nid, _ = self._current
        if kind == "root" or self._running:
            return
        net = self._editor.network(nid)
        answer = QMessageBox.question(
            self,
            "Remove network",
            f"Remove the network {net.name}? Its saved responder and send rows go too.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._try(lambda: self._editor.remove(nid))
        self._current = ("root", 0, "")
        self._rebuild_tree()

    def duplicate_selected(self) -> None:
        nid = self._current[1]
        ok, new = self._try(lambda: self._editor.duplicate(nid))
        if ok and new is not None:
            self._rebuild_tree()
            self.select_node(new)

    def remove_database(self, path: str) -> None:
        nid = self._current[1]
        paths = tuple(p for p in self._editor.network(nid).databases if p != path)
        self._set_databases(nid, paths)

    def rescan(self) -> None:
        try:
            self._scan = self._scan_fn()
        except Exception as exc:  # a broken driver must not close the dialog
            self._scan = ScanResult(errors={"scan": str(exc) or type(exc).__name__})
        errors = [f"{name}: {msg}" for name, msg in sorted(self._scan.errors.items())]
        self.scan_label.setText("\n".join(errors))

    # ================================================================ tree

    def _rebuild_tree(self) -> None:
        kind, nid, path = self._current
        self.tree.blockSignals(True)
        self.tree.clear()
        root = QTreeWidgetItem(["Networks"])
        root.setData(0, _KEY, ("root", 0, ""))
        self.tree.addTopLevelItem(root)
        for bus_kind, label in ((BusKind.CAN, "CAN Networks"), (BusKind.LIN, "LIN Networks")):
            group = QTreeWidgetItem([label])
            group.setData(0, _KEY, ("root", 0, bus_kind.value))
            root.addChild(group)
            for net in self._editor.config.networks:
                if net.kind is bus_kind:
                    group.addChild(self._network_item(net))
        self.tree.expandAll()
        self.tree.blockSignals(False)
        item = self._find(kind, nid, path) or self._find("network", nid) or root
        self.tree.setCurrentItem(item)
        self._show_current()

    def _network_item(self, net: NetworkDef) -> QTreeWidgetItem:
        mark = "●" if net.enabled else "○"
        channel = self._channel_label(net.channel)
        title = f"{mark} {net.name}" + (f"    [{channel}]" if net.channel else "")
        item = QTreeWidgetItem([title])
        item.setData(0, _KEY, ("network", net.id, ""))
        chan = QTreeWidgetItem([f"Channel: {channel or '(none)'}"])
        chan.setData(0, _KEY, ("channel", net.id, ""))
        dbs = QTreeWidgetItem(["Databases"])
        dbs.setData(0, _KEY, ("databases", net.id, ""))
        issues = self._database_issues(net)
        flagged = {i.source for i in issues}
        for path in net.databases:
            name = PurePath(path).name or path
            node = QTreeWidgetItem([f"{name} ⚠" if path in flagged else name])
            node.setToolTip(0, path)
            node.setData(0, _KEY, ("file", net.id, path))
            dbs.addChild(node)
        item.addChild(chan)
        item.addChild(dbs)
        return item

    def _find(self, kind: str, nid: int, path: str = "") -> QTreeWidgetItem | None:
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item is None:
                continue
            if item.data(0, _KEY) == (kind, nid, path):
                return item
            stack.extend(item.child(i) for i in range(item.childCount()))
        return None

    def _channel_label(self, ref: ChannelRef | None) -> str:
        if ref is None:
            return ""
        for info in self._scan.channels:
            if info.ref == ref:
                return info.device
        return f"{ref.backend} {ref.channel_id} (not found)"

    def _database_issues(self, net: NetworkDef) -> list[DatabaseIssue]:
        key = (net.id, net.databases)
        if key not in self._issues:
            try:
                self._issues[key] = self._editor.database_issues(net.id)
            except Exception:  # a database the parser chokes on: reported on Reload
                self._issues[key] = []
        return self._issues[key]

    def _context_menu(self, pos: QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        kind, nid, group = item.data(0, _KEY)
        menu = QMenu(self)
        if kind == "root":
            if group in ("", BusKind.CAN.value):
                menu.addAction("Add CAN network", lambda: self.add_network(BusKind.CAN))
            if group in ("", BusKind.LIN.value):
                menu.addAction("Add LIN network", lambda: self.add_network(BusKind.LIN))
        else:
            self.tree.setCurrentItem(item)
            net = self._editor.network(nid)
            toggle = "Set inactive" if net.enabled else "Set active"
            menu.addAction(toggle, lambda: self._set_active(not net.enabled))
            menu.addAction("Duplicate", self.duplicate_selected)
            menu.addAction("Remove", self.remove_selected)
        for action in menu.actions():
            action.setEnabled(not self._running)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    # ================================================================ right side

    def _show_current(self) -> None:
        item = self.tree.currentItem()
        key = item.data(0, _KEY) if item is not None else ("root", 0, "")
        self._current = key
        kind, nid, _ = key
        self._loading = True
        try:
            if kind == "network":
                self._fill_network(self._editor.network(nid))
                self.pages.setCurrentWidget(self._network_page)
            elif kind == "channel":
                self._fill_channels(nid)
                self.pages.setCurrentWidget(self._channel_page)
            elif kind in ("databases", "file"):
                self._fill_databases(self._editor.network(nid))
                self.pages.setCurrentWidget(self._db_page)
            else:
                self.pages.setCurrentWidget(self._empty_page)
        finally:
            self._loading = False

    def _fill_network(self, net: NetworkDef) -> None:
        self.name_edit.setText(net.name)  # a refused name is dropped when leaving the node
        self._show_name_error("")
        self.active_check.setChecked(net.enabled)
        self.active_check.setEnabled(not self._running)
        is_lin = isinstance(net.params, LinParams)
        self.lin_box.setVisible(is_lin)
        self.can_box.setVisible(not is_lin)
        self.lin_box.setEnabled(not self._running)
        self.can_box.setEnabled(not self._running)
        self.params_error.setText("")
        if isinstance(net.params, LinParams):
            self.role_combo.setCurrentIndex(self.role_combo.findData(net.params.role))
            self.baud_spin.setValue(net.params.baudrate)
            self.version_combo.setCurrentIndex(self.version_combo.findData(net.params.version))
        else:
            self.bitrate_combo.setCurrentText(str(net.params.bitrate))
            self.fd_check.setChecked(net.params.fd)
            self.data_bitrate_combo.setCurrentText(str(net.params.data_bitrate or 2_000_000))
            self.data_bitrate_combo.setEnabled(net.params.fd)
            self.listen_only_check.setChecked(net.params.listen_only)
        self.send_frames_button.setVisible(not is_lin)

    def _fill_channels(self, nid: int) -> None:
        net = self._editor.network(nid)
        combo = self.channel_combo
        combo.clear()
        combo.addItem("(none)", None)
        for choice in self._editor.channel_choices(nid, self._scan):
            text = f"{choice.label}  ({choice.note})" if choice.note else choice.label
            combo.addItem(text, choice.ref)
            model = combo.model()
            if isinstance(model, QStandardItemModel):
                model.item(combo.count() - 1).setEnabled(choice.enabled)
        combo.setCurrentIndex(max(self.channel_index(net.channel), 0))
        combo.setEnabled(not self._running)
        self.scan_button.setEnabled(not self._running)

    def _fill_databases(self, net: NetworkDef) -> None:
        self.db_list.clear()
        for path in net.databases:
            self.db_list.addItem(path)
        issues = self._database_issues(net)
        self.db_issues_label.setText("\n".join(f"⚠ {issue}" for issue in issues))

    # ================================================================ edits

    def _try[T](self, action: Callable[[], T]) -> tuple[bool, T | None]:
        """Run an editor action; an EditorError is shown and gives ``(False, None)``."""
        try:
            return True, action()
        except EditorError as exc:
            QMessageBox.warning(self, "Network setup", str(exc))
            return False, None

    def _show_name_error(self, text: str) -> None:
        self.name_error.setText(text)
        self.ok_button.setEnabled(not text)

    def _rename(self, text: str) -> None:
        if self._loading or self._current[0] != "network":
            return
        nid = self._current[1]
        try:
            self._editor.rename(nid, text)
        except EditorError as exc:
            self._show_name_error(str(exc))
            return
        self._show_name_error("")
        item = self._find("network", nid)
        if item is not None:
            net = self._editor.network(nid)
            mark = "●" if net.enabled else "○"
            channel = self._channel_label(net.channel)
            item.setText(0, f"{mark} {net.name}" + (f"    [{channel}]" if net.channel else ""))

    def _set_active(self, on: bool) -> None:
        if self._loading or self._current[0] == "root":
            return
        nid = self._current[1]
        if self._try(lambda: self._editor.set_active(nid, on))[0]:
            self._rebuild_tree()

    def _params_changed(self, *_: object) -> None:
        if self._loading or self._current[0] != "network":
            return
        net = self._editor.network(self._current[1])
        self.data_bitrate_combo.setEnabled(self.fd_check.isChecked())
        try:
            params: LinParams | CanParams
            if net.kind is BusKind.LIN:
                params = LinParams(
                    self.role_combo.currentData(),
                    self.baud_spin.value(),
                    self.version_combo.currentData(),
                )
            else:
                fd = self.fd_check.isChecked()
                params = CanParams(
                    bitrate=_int(self.bitrate_combo.currentText(), "Bitrate"),
                    fd=fd,
                    data_bitrate=(
                        _int(self.data_bitrate_combo.currentText(), "Data bitrate") if fd else None
                    ),
                    listen_only=self.listen_only_check.isChecked(),
                    sample_point=net.params.sample_point
                    if isinstance(net.params, CanParams)
                    else None,
                )
            self._editor.set_params(net.id, params)
        except (ValueError, EditorError) as exc:
            self.params_error.setText(str(exc))
            self.ok_button.setEnabled(False)
            return
        self.params_error.setText("")
        self.ok_button.setEnabled(not self.name_error.text())

    def _channel_activated(self, index: int) -> None:
        self.choose_channel(self.channel_combo.itemData(index))

    def _rescan_clicked(self) -> None:
        self.rescan()
        self._rebuild_tree()

    def _set_databases(self, nid: int, paths: tuple[str, ...]) -> None:
        if self._try(lambda: self._editor.set_databases(nid, paths))[0]:
            self._rebuild_tree()

    def _add_databases(self) -> None:
        nid = self._current[1]
        net = self._editor.network(nid)
        files, _ = QFileDialog.getOpenFileNames(
            self, "Add database", "", f"{_FILE_FILTER[net.kind]};;All files (*)"
        )
        new = tuple(f for f in files if f not in net.databases)
        if new:
            self._set_databases(nid, net.databases + new)

    def _selected_database(self) -> str | None:
        item = self.db_list.currentItem()
        return item.text() if item is not None else None

    def _remove_selected_database(self) -> None:
        path = self._selected_database()
        if path is not None:
            self.remove_database(path)

    def _move_database(self, step: int) -> None:
        path = self._selected_database()
        nid = self._current[1]
        if path is None:
            return
        paths = list(self._editor.network(nid).databases)
        i = paths.index(path)
        j = i + step
        if not 0 <= j < len(paths):
            return
        paths[i], paths[j] = paths[j], paths[i]
        self._set_databases(nid, tuple(paths))
        self.db_list.setCurrentRow(j)

    def _reload_databases(self) -> None:
        nid = self._current[1]
        self.reloaded.add(nid)
        self._issues = {k: v for k, v in self._issues.items() if k[0] != nid}
        self._rebuild_tree()


def _int(text: str, what: str) -> int:
    try:
        value = int(text.strip())
    except ValueError:
        raise ValueError(f"{what} must be a whole number") from None
    if value <= 0:
        raise ValueError(f"{what} must be positive")
    return value
