"""Trace window: Scroll mode (every event) and Fixed mode (one row per network and id).

Every network shows in one Trace with a colored Network column; the ``Networks``
menu hides networks (TR-14).
"""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QSize
from PySide6.QtGui import QFont, QPainter, QTextDocument
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from bm_app.measurement import Measurement
from bm_app.trace_presenter import FixedTable, network_colors
from bm_core.trace_store import TraceStore
from bm_core.types import BusEvent
from bm_gui.trace_models import HTML_ROLE, FixedModel, NetworkLabels, ScrollModel

SCROLL, FIXED = 0, 1
# initial column widths in pixels (the user can drag them)
SCROLL_WIDTHS = (110, 90, 40, 95, 170, 40, 190, 80, 330, 120)
FIXED_WIDTHS = (90, 95, 170, 40, 70, 200, 200, 330, 160)


class _HtmlDelegate(QStyledItemDelegate):
    """Paints cells that carry HTML (changed bytes highlighted) in Fixed mode."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        html = index.data(HTML_ROLE)
        if not html:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        doc = QTextDocument()
        doc.setDefaultFont(opt.font)
        doc.setHtml(html)
        doc.setTextWidth(-1)
        painter.save()
        painter.translate(
            opt.rect.left() + 3, opt.rect.top() + (opt.rect.height() - doc.size().height()) / 2
        )
        doc.drawContents(painter)
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        return super().sizeHint(option, index)


class TraceDock(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._measurement: Measurement | None = None
        self._fixed_table = FixedTable()
        self.labels = NetworkLabels()
        # placeholders until a measurement is set
        self._scroll = ScrollModel(TraceStore(1), {}, self, labels=self.labels)
        self._fixed = FixedModel(self._fixed_table, {}, self, labels=self.labels)
        self._db_signature: tuple[int, ...] = ()

        # ----- toolbar
        self._filter = QLineEdit()
        self._filter.setPlaceholderText("ID / frame / signal name")
        self._filter.setClearButtonEnabled(True)
        self._errors_only = QCheckBox("Errors only")
        self._decoded = QCheckBox("Decoded")
        self._decoded.setChecked(True)
        self._autoscroll = QCheckBox("Auto-scroll")
        self._autoscroll.setChecked(True)
        self._expand = QPushButton("Expand all")
        self._collapse = QPushButton("Collapse all")
        self._scroll_button = QPushButton("Scroll")
        self._fixed_button = QPushButton("Fixed")
        for button in (self._scroll_button, self._fixed_button):
            button.setCheckable(True)
        self._scroll_button.setChecked(True)
        self._modes = QButtonGroup(self)
        self._modes.setExclusive(True)
        self._modes.addButton(self._scroll_button, SCROLL)
        self._modes.addButton(self._fixed_button, FIXED)
        self.clear_button = QPushButton("Clear")
        self._count = QLabel("0 events")
        self.networks_button = QToolButton()
        self.networks_button.setText("Networks")
        self.networks_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._networks_menu = QMenu(self)
        self.networks_button.setMenu(self._networks_menu)

        bar = QHBoxLayout()
        for widget in (
            self._filter, self.networks_button, self._errors_only, self._decoded,
            self._autoscroll, self._expand, self._collapse,
        ):  # fmt: skip
            bar.addWidget(widget, 1 if widget is self._filter else 0)
        bar.addStretch(1)
        bar.addWidget(QLabel("Mode:"))
        bar.addWidget(self._scroll_button)
        bar.addWidget(self._fixed_button)
        bar.addWidget(self.clear_button)

        # ----- views
        self.scroll_view = self._make_view(self._scroll, SCROLL_WIDTHS)
        self.fixed_view = self._make_view(self._fixed, FIXED_WIDTHS)
        self.fixed_view.setItemDelegateForColumn(6, _HtmlDelegate(self.fixed_view))
        self._stack = QStackedWidget()
        self._stack.addWidget(self.scroll_view)
        self._stack.addWidget(self.fixed_view)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(bar)
        layout.addWidget(self._stack, 1)
        layout.addWidget(self._count)

        self._filter.textChanged.connect(self._apply_filter)
        self._errors_only.toggled.connect(self._apply_filter)
        self._decoded.toggled.connect(self._apply_decoded_column)
        self._modes.idToggled.connect(self._on_mode)
        self._expand.clicked.connect(self._expand_all)
        self._collapse.clicked.connect(self._collapse_all)
        self.clear_button.clicked.connect(self.clear)
        self._apply_decoded_column()

    @staticmethod
    def _make_view(model: ScrollModel | FixedModel, widths: tuple[int, ...]) -> QTreeView:
        view = QTreeView()
        view.setModel(model)
        view.setUniformRowHeights(True)
        view.setAlternatingRowColors(True)
        view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        view.setRootIsDecorated(True)
        view.setItemsExpandable(True)
        view.setFont(_mono(view.font()))
        for column, width in enumerate(widths):
            view.setColumnWidth(column, width)
        view.header().setStretchLastSection(True)
        return view

    # ------------------------------------------------------------ measurement

    def set_measurement(self, measurement: Measurement | None) -> None:
        self._measurement = measurement
        self._fixed_table.clear()
        if measurement is not None:
            nets = measurement.config.networks
            self.labels.set({n.id: n.name for n in nets}, network_colors(n.id for n in nets))
            self._scroll.set_store(measurement.trace, measurement.databases())
            self._fixed.set_databases(measurement.databases())
        self._fill_networks_menu()
        self._db_signature = self._signature()
        self._apply_filter()
        self._update_count()

    def _signature(self) -> tuple[int, ...]:
        """Identity of every network's database, to notice a reload."""
        if self._measurement is None:
            return ()
        return tuple(id(db) for db in self._measurement.databases().values())

    def _fill_networks_menu(self) -> None:
        """One check per network; networks hidden before stay hidden (new ones show)."""
        hidden = {a.data() for a in self._networks_menu.actions() if not a.isChecked()}
        self._networks_menu.clear()
        if self._measurement is None:
            return
        for net in self._measurement.config.networks:
            action = self._networks_menu.addAction(net.name)
            action.setCheckable(True)
            action.setChecked(net.id not in hidden)
            action.setData(net.id)
            action.toggled.connect(self._apply_filter)

    def set_network_filter(self, network_ids: set[int] | None) -> None:
        """Show only these networks; ``None`` shows every network."""
        for action in self._networks_menu.actions():
            action.blockSignals(True)
            action.setChecked(network_ids is None or action.data() in network_ids)
            action.blockSignals(False)
        self._apply_filter()

    def selected_networks(self) -> frozenset[int]:
        """The networks shown; empty = every network (no filter)."""
        actions = self._networks_menu.actions()
        chosen = frozenset(a.data() for a in actions if a.isChecked())
        if len(chosen) == len(actions):
            self.networks_button.setText("Networks")
            return frozenset()
        self.networks_button.setText(f"Networks ({len(chosen)}/{len(actions)})")
        return chosen or frozenset({-1})  # none checked: show nothing

    def on_events(self, events: list[BusEvent]) -> None:
        """Connected to ``MainWindow.events_drained``."""
        if self._measurement is None:
            return
        signature = self._signature()
        if signature != self._db_signature:  # files were reloaded: names may have changed
            self._db_signature = signature
            self._apply_filter()
        added = self._scroll.refresh()
        touched = self._fixed_table.update(events)
        self._fixed.refresh(touched)
        if added and self._autoscroll.isChecked() and self._stack.currentIndex() == SCROLL:
            self.scroll_view.scrollToBottom()
        self._update_count()

    def clear(self) -> None:
        """Remove every frame from the window and free the memory they used.

        The trace memory is shared, so every other Trace window must
        :meth:`reset_view` too (the main window does that)."""
        if self._measurement is not None:
            self._measurement.clear()
        self.reset_view()

    def reset_view(self) -> None:
        """Forget what this window shows (after the shared trace was cleared)."""
        self._fixed_table.clear()
        self._scroll.set_store(self._scroll._store, self._scroll._databases)
        self._fixed.rebuild()
        self._update_count()

    # ------------------------------------------------------------ saved filter

    def filter_config(self) -> tuple[tuple[int, ...], str, bool]:
        """(networks, text, errors_only) to save; empty networks = every network."""
        return (
            tuple(sorted(n for n in self.selected_networks() if n >= 0)),
            self._filter.text(),
            self._errors_only.isChecked(),
        )

    def apply_filter_config(
        self, networks: set[int] | None, text: str = "", errors_only: bool = False
    ) -> None:
        for widget in (self._filter, self._errors_only):
            widget.blockSignals(True)
        self._filter.setText(text)
        self._errors_only.setChecked(errors_only)
        for widget in (self._filter, self._errors_only):
            widget.blockSignals(False)
        self.set_network_filter(networks or None)

    # ------------------------------------------------------------ view settings

    def _apply_filter(self) -> None:
        text, errors = self._filter.text(), self._errors_only.isChecked()
        networks = self.selected_networks()
        self._scroll.set_filter(text, errors, networks)
        self._fixed.set_filter(text, errors, networks)
        self._update_count()

    def _apply_decoded_column(self) -> None:
        show = self._decoded.isChecked()
        self.scroll_view.setColumnHidden(self._scroll.decoded_column, not show)
        self.fixed_view.setColumnHidden(self._fixed.decoded_column, not show)

    def _on_mode(self, mode: int, checked: bool) -> None:
        if checked:
            self._stack.setCurrentIndex(mode)
            self._update_count()

    def _current_view(self) -> QTreeView:
        return self.fixed_view if self._stack.currentIndex() == FIXED else self.scroll_view

    def _expand_all(self) -> None:
        self._current_view().expandAll()

    def _collapse_all(self) -> None:
        self._current_view().collapseAll()

    @property
    def mode(self) -> int:
        return self._stack.currentIndex()

    def _update_count(self) -> None:
        if self._stack.currentIndex() == FIXED:
            self._count.setText(f"{self._fixed.top_count()} frame ids")
        else:
            self._count.setText(f"{self._scroll.top_count():,} events")


def _mono(font: QFont) -> QFont:
    font.setFamilies(["Consolas", "DejaVu Sans Mono", "monospace"])
    return font
