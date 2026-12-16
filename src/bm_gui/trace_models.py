"""Tree models of the Trace window: frames on top, their signals as children.

Rows are produced on demand from the TraceStore (Scroll mode) or the FixedTable
(Fixed mode), so a million events do not become a million Python objects.
Signals are decoded from the LDF only for rows that are shown.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QAbstractItemModel, QModelIndex, QObject, QPersistentModelIndex, Qt
from PySide6.QtGui import QBrush, QColor, QFont

from bm_app.trace_presenter import (
    DatabaseMap,
    FixedRow,
    FixedTable,
    RowText,
    decode_fixed,
    decode_row,
    describe_row,
    format_cycle,
    frame_name,
    id_matcher,
    row_matcher,
    summarize,
)
from bm_core.codec import DecodedSignal
from bm_core.db import FrameKey, SignalDatabase
from bm_core.trace_store import TraceStore, TraceView
from bm_core.types import BusEvent

HTML_ROLE = Qt.ItemDataRole.UserRole + 1
_ERROR_BG = QBrush(QColor("#ffd9d9"))
_ERROR_FG = QBrush(QColor("#7a0000"))
_SIGNAL_FG = QBrush(QColor("#4a6fa5"))

SCROLL_COLUMNS = (
    "Time (s)", "Dir", "ID", "Frame", "DLC", "Data", "Checksum", "Decoded", "Note",
)  # fmt: skip
FIXED_COLUMNS = (
    "ID", "Frame", "Dir", "Count", "Cycle avg / min / max (ms)", "Data", "Decoded", "Last error",
)  # fmt: skip


class _TreeModel(QAbstractItemModel):
    """Common tree mechanics. internalId 0 = top-level row, n>0 = child of the top row whose
    key is n-1. The key is the row position unless a model keeps a stabler one (the scroll
    model uses the event's sequence number, so children survive rows leaving at the top)."""

    columns: tuple[str, ...] = ()
    decoded_column = -1

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._children_cache: dict[int, list[DecodedSignal]] = {}

    # ----- to implement
    def top_count(self) -> int:
        raise NotImplementedError

    def top_cells(self, row: int) -> list[str]:
        raise NotImplementedError

    def top_is_error(self, row: int) -> bool:
        raise NotImplementedError

    def top_signals(self, row: int) -> list[DecodedSignal]:
        raise NotImplementedError

    def signal_cells(self, signal: DecodedSignal) -> list[str]:
        raise NotImplementedError

    def top_html(self, row: int, column: int) -> str | None:
        return None

    def _key_of(self, row: int) -> int:
        return row

    def _row_of(self, key: int) -> int | None:
        return key

    # ----- tree structure
    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: B008
        return len(self.columns)

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: B008
        if not parent.isValid():
            return self.top_count()
        if parent.internalId() == 0 and parent.column() == 0:
            return len(self._signals(self._key_of(parent.row())))
        return 0

    def index(
        self,
        row: int,
        column: int,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> QModelIndex:
        if row < 0 or column < 0 or column >= len(self.columns):
            return QModelIndex()
        if not parent.isValid():
            if row >= self.top_count():
                return QModelIndex()
            return self.createIndex(row, column, 0)
        if parent.internalId() != 0:
            return QModelIndex()
        return self.createIndex(row, column, self._key_of(parent.row()) + 1)

    def parent(self, index: QModelIndex | QPersistentModelIndex = QModelIndex()) -> QModelIndex:  # type: ignore[override]  # noqa: B008
        if not index.isValid() or index.internalId() == 0:
            return QModelIndex()
        row = self._row_of(index.internalId() - 1)
        return QModelIndex() if row is None else self.createIndex(row, 0, 0)

    def hasChildren(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> bool:  # noqa: B008
        return self.rowCount(parent) > 0

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section]
        return None

    def _signals(self, key: int) -> list[DecodedSignal]:
        cached = self._children_cache.get(key)
        if cached is None:
            row = self._row_of(key)
            if row is None:
                return []
            if len(self._children_cache) > 2000:
                self._children_cache.clear()
            cached = self._children_cache[key] = self.top_signals(row)
        return cached

    # ----- data
    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if not index.isValid():
            return None
        if index.internalId() == 0:
            row = index.row()
            if role == Qt.ItemDataRole.DisplayRole:
                return self.top_cells(row)[index.column()]
            if role == HTML_ROLE:
                return self.top_html(row, index.column())
            if role == Qt.ItemDataRole.BackgroundRole and self.top_is_error(row):
                return _ERROR_BG
            if role == Qt.ItemDataRole.ForegroundRole and self.top_is_error(row):
                return _ERROR_FG
            return None
        signals = self._signals(index.internalId() - 1)
        if index.row() >= len(signals):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.signal_cells(signals[index.row()])[index.column()]
        if role == Qt.ItemDataRole.ForegroundRole:
            return _SIGNAL_FG
        if role == Qt.ItemDataRole.FontRole:
            font = QFont()
            font.setItalic(True)
            return font
        return None

    def _expand_column(self) -> int:
        return 0

    def reset(self) -> None:
        self.beginResetModel()
        self._children_cache.clear()
        self.endResetModel()


class ScrollModel(_TreeModel):
    columns = SCROLL_COLUMNS
    decoded_column = 7

    def __init__(
        self, store: TraceStore, databases: DatabaseMap, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._databases = databases
        self._store = store
        self._errors_only = False
        self._text = ""
        self._view: TraceView = store.view(row_matcher("", False, databases))
        self._cached_row: tuple[int, RowText] | None = None

    # ----- filter / source
    def set_filter(self, text: str, errors_only: bool) -> None:
        self._text, self._errors_only = text, errors_only
        self._rebuild_view()

    def set_store(self, store: TraceStore, databases: DatabaseMap) -> None:
        self._store, self._databases = store, databases
        self._rebuild_view()

    def _rebuild_view(self) -> None:
        self.beginResetModel()
        self._children_cache.clear()
        self._cached_row = None
        self._view = self._store.view(row_matcher(self._text, self._errors_only, self._databases))
        self.endResetModel()

    def refresh(self) -> int:
        """Call after events were appended to the store. Returns the number of new rows.

        Rows the ring overwrote (or Clear dropped) leave at the top, new rows join at
        the bottom; the model is never reset, so a full ring stays cheap.
        """
        view = self._view
        gone = view.overwritten()
        if gone:
            self.beginRemoveRows(QModelIndex(), 0, gone - 1)
            view.drop_overwritten()
            self._cached_row = None  # keyed by position
            self.endRemoveRows()
        old = len(view)
        view.refresh()
        new = len(view)
        if new > old:
            self.beginInsertRows(QModelIndex(), old, new - 1)
            self.endInsertRows()
        return max(0, new - old)

    # ----- rows
    def top_count(self) -> int:
        return len(self._view)

    def _key_of(self, row: int) -> int:
        return self._view.seq(row)

    def _row_of(self, key: int) -> int | None:
        return self._view.position_of(key)

    def _text_of(self, row: int) -> RowText:
        cached = self._cached_row
        if cached is not None and cached[0] == row:
            return cached[1]
        text = describe_row(self._view.row(row), self._databases)
        self._cached_row = (row, text)
        return text

    def top_cells(self, row: int) -> list[str]:
        t = self._text_of(row)
        return [
            t.time_s, t.direction, t.frame_id, t.frame_name, t.dlc,
            t.data, t.checksum, t.decoded, t.note,
        ]  # fmt: skip

    def top_is_error(self, row: int) -> bool:
        return self._text_of(row).is_error

    def top_signals(self, row: int) -> list[DecodedSignal]:
        return decode_row(self._view.row(row), self._databases)

    def signal_cells(self, signal: DecodedSignal) -> list[str]:
        raw = (
            signal.raw.hex(" ").upper()
            if isinstance(signal.raw, bytes)
            else f"raw 0x{signal.raw:02X}"
        )
        return ["", "", "", signal.name, "", raw, "", signal.display, ""]

    def _expand_column(self) -> int:
        return 3

    def event_at(self, row: int) -> BusEvent:
        return self._view[row]


class FixedModel(_TreeModel):
    columns = FIXED_COLUMNS
    decoded_column = 6

    def __init__(
        self, table: FixedTable, db: SignalDatabase | None, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._table = table
        self._text = ""
        self._errors_only = False
        self._ids: list[int] = []
        self._match: Callable[[FixedRow], bool] = id_matcher("", False, db)

    def set_filter(self, text: str, errors_only: bool) -> None:
        self._text, self._errors_only = text, errors_only
        self._match = id_matcher(text, errors_only, self._db)
        self.rebuild()

    @property
    def database(self) -> SignalDatabase | None:
        return self._db

    def set_database(self, db: SignalDatabase | None) -> None:
        """The database of the LIN network the Fixed mode shows (one network until phase 4)."""
        self._db = db
        self._match = id_matcher(self._text, self._errors_only, db)
        self.rebuild()

    def rebuild(self) -> None:
        self.beginResetModel()
        self._children_cache.clear()
        self._ids = [i for i in self._table.sorted_ids() if self._match(self._table.rows[i])]
        self.endResetModel()

    def refresh(self, touched: set[int]) -> bool:
        """Apply table changes. Returns True when the set of rows changed (model was reset)."""
        wanted = [i for i in self._table.sorted_ids() if self._match(self._table.rows[i])]
        if wanted != self._ids:
            self.beginResetModel()
            self._children_cache.clear()
            self._ids = wanted
            self.endResetModel()
            return True
        positions = [p for p, i in enumerate(self._ids) if i in touched]
        for p in positions:
            self._children_cache.pop(p, None)
        if positions:
            top, bottom = min(positions), max(positions)
            self.dataChanged.emit(
                self.createIndex(top, 0, 0), self.createIndex(bottom, len(self.columns) - 1, 0)
            )
        return False

    def frame_id_at(self, row: int) -> int:
        return self._ids[row]

    def row_of_frame(self, frame_id: int) -> int | None:
        try:
            return self._ids.index(frame_id)
        except ValueError:
            return None

    # ----- rows
    def _row(self, row: int) -> FixedRow:
        return self._table.rows[self._ids[row]]

    def top_count(self) -> int:
        return len(self._ids)

    def top_cells(self, row: int) -> list[str]:
        r = self._row(row)
        name = frame_name(self._db, FrameKey(r.frame_id))
        decoded = summarize(decode_fixed(r, self._db))
        last_error = ""
        if r.last_error:
            last_error = f"{r.last_error} ({r.errors})"
        return [
            f"0x{r.frame_id:02X}", name, "Tx" if r.direction.name == "TX" else "Rx",
            f"{r.count:,}", format_cycle(r), r.data.hex(" ").upper() if r.data else "-",
            decoded, last_error,
        ]  # fmt: skip

    def top_is_error(self, row: int) -> bool:
        return self._row(row).errors > 0 and self._row(row).last_error != ""

    def top_signals(self, row: int) -> list[DecodedSignal]:
        return decode_fixed(self._row(row), self._db)

    def signal_cells(self, signal: DecodedSignal) -> list[str]:
        raw = (
            signal.raw.hex(" ").upper()
            if isinstance(signal.raw, bytes)
            else f"raw 0x{signal.raw:02X}"
        )
        return ["", signal.name, "", "", "", raw, signal.display, ""]

    def _expand_column(self) -> int:
        return 1

    def top_html(self, row: int, column: int) -> str | None:
        if column != 5:
            return None
        r = self._row(row)
        if not r.data:
            return None
        parts = [
            f'<span style="background-color:#b8860b;color:#fff">{b:02X}</span>'
            if i in r.changed
            else f"{b:02X}"
            for i, b in enumerate(r.data)
        ]
        return " ".join(parts)
