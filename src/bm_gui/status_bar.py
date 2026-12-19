"""Status bar: one label per Active network with a state dot (MEA-06).

- CAN: ``Body_CAN ● 2140 fr/s 38%``
- LIN: ``Seat_LIN ● Master 19200``

Grey = stopped, green = running, red = error (the tooltip says why).
"""

from __future__ import annotations

import html
from collections.abc import Mapping

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from bm_app.measurement import Measurement, NetworkRuntime, NetworkState
from bm_core.network import BusKind, NetworkDef
from bm_core.types import Role

STOPPED, RUNNING, ERROR = "stopped", "running", "error"
_DOT_COLOR = {STOPPED: "#9e9e9e", RUNNING: "#2e7d32", ERROR: "#c62828"}
_STATE_WORD = {STOPPED: "Stopped", RUNNING: "Running", ERROR: "Error"}


class NetworkStatusBar(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.labels: dict[int, QLabel] = {}
        self._states: dict[int, str] = {}
        self._plain: dict[int, str] = {}
        self._empty = QLabel("No active network: open Network setup")
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(18)
        self._layout.addWidget(self._empty)
        self._layout.addStretch(1)

    def update_from(
        self, measurement: Measurement | None, failed: Mapping[int, str] | None = None
    ) -> None:
        """Show every Active network of ``measurement``; ``failed``: reasons from the last
        prepare/Start report for networks that could not be set up or opened."""
        failed = failed or {}
        nets = [n for n in measurement.config.networks if n.enabled] if measurement else []
        wanted = [n.id for n in nets]
        if list(self.labels) != wanted:
            for label in self.labels.values():
                self._layout.removeWidget(label)
                label.deleteLater()
            self.labels = {}
            for i, nid in enumerate(wanted):
                label = QLabel()
                self.labels[nid] = label
                self._layout.insertWidget(i, label)
        self._empty.setVisible(not wanted)
        self._states = {}
        self._plain = {}
        for net in nets:
            runtime = measurement.networks.get(net.id) if measurement else None
            self._show(net, runtime, failed.get(net.id))

    def _show(self, net: NetworkDef, runtime: NetworkRuntime | None, failure: str | None) -> None:
        label = self.labels[net.id]
        reason = ""
        if runtime is not None and runtime.state is NetworkState.RUNNING:
            state = RUNNING
        elif runtime is not None and runtime.state is NetworkState.ERROR:
            state = ERROR
            reason = str(runtime.last_error or failure or "failed")
        elif runtime is None and failure:
            state = ERROR
            reason = failure
        else:
            state = STOPPED
        detail = _detail(net, runtime)
        self._states[net.id] = state
        self._plain[net.id] = f"{net.name} [{_STATE_WORD[state]}] {detail}".strip()
        dot = f'<span style="color:{_DOT_COLOR[state]}">●</span>'
        label.setText(f"<b>{html.escape(net.name)}</b> {dot} {html.escape(detail)}")
        label.setToolTip(f"{net.name}: {reason}" if reason else f"{net.name}: {_STATE_WORD[state]}")

    def state(self, network_id: int) -> str:
        return self._states[network_id]

    def text(self) -> str:
        """Plain text of every label (tests, accessibility)."""
        return " | ".join(self._plain.values())


def _detail(net: NetworkDef, runtime: NetworkRuntime | None) -> str:
    if net.kind is BusKind.CAN:
        if runtime is None:
            return ""
        snap = runtime.stats.snapshot()
        return f"{snap.frames_per_s:.0f} fr/s {snap.bus_load * 100:.0f}%"
    params = net.params
    role = getattr(params, "role", Role.MASTER)
    baud = getattr(params, "baudrate", 0)
    return f"{'Master' if role is Role.MASTER else 'Slave'} {baud}"
