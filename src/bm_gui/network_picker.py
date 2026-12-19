"""Network combo at the top of the Scheduler, Responder and Signals docks (GUI-01, GUI-02)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from bm_app.measurement import Measurement, NetworkRuntime
from bm_core.network import BusKind


class NetworkPicker(QWidget):
    #: the runtime to show (None when the measurement has no matching network)
    runtime_selected = Signal(object)

    def __init__(self, kinds: frozenset[BusKind], empty_hint: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._kinds = kinds
        self._empty_hint = empty_hint
        self._measurement: Measurement | None = None
        self._chosen: int | None = None  # network id the user picked last
        self.combo = QComboBox()
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Network:"))
        row.addWidget(self.combo, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.hint)
        self.hint.hide()
        self.combo.currentIndexChanged.connect(self._on_index)

    def set_measurement(self, measurement: Measurement | None) -> None:
        """List the matching networks; the network picked before stays picked if it exists."""
        self._measurement = measurement
        runtimes = self._runtimes()
        self.combo.blockSignals(True)
        self.combo.clear()
        for runtime in runtimes:
            self.combo.addItem(runtime.name, runtime.id)
        index = self.combo.findData(self._chosen) if self._chosen is not None else -1
        self.combo.setCurrentIndex(max(index, 0) if runtimes else -1)
        self.combo.blockSignals(False)
        self.combo.setEnabled(bool(runtimes))
        self.hint.setText("" if runtimes else self._empty_hint)
        self.hint.setVisible(not runtimes)
        self.runtime_selected.emit(self.current_runtime())

    def _runtimes(self) -> list[NetworkRuntime]:
        if self._measurement is None:
            return []
        return [r for r in self._measurement.networks.values() if r.kind in self._kinds]

    def current_runtime(self) -> NetworkRuntime | None:
        nid = self.combo.currentData()
        if self._measurement is None or nid is None:
            return None
        return self._measurement.networks.get(nid)

    def _on_index(self, _index: int) -> None:
        self._chosen = self.combo.currentData()
        self.runtime_selected.emit(self.current_runtime())
