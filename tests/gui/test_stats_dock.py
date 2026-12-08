"""Task 2.7: Signals & statistics dock and the final window layout (offscreen)."""

from pathlib import Path

from PySide6.QtWidgets import QApplication

from lin_app.connection import ConnectionRequest, open_session
from lin_core.bus import ChannelInfo
from lin_core.types import ChecksumModel, Direction, EventKind, LinEvent, LinVersion, Role
from lin_gui.main_window import MainWindow
from lin_gui.stats_dock import StatsDock

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


def good(frame_id: int, t_us: int, data: bytes) -> LinEvent:
    return LinEvent(
        t_us=t_us, kind=EventKind.FRAME, frame_id=frame_id, data=data, checksum=0,
        checksum_model=ChecksumModel.ENHANCED, direction=Direction.RX,
    )  # fmt: skip


def test_shows_stats_and_signal_values(qapp: QApplication) -> None:
    session = open_session(ConnectionRequest(SIM, Role.MASTER, 19200, LinVersion.V2_2, SAMPLE))
    dock = StatsDock()
    dock.set_session(session)
    events = [
        good(0x30, 10_000, bytes([5, 0, 0])),
        LinEvent(t_us=20_000, kind=EventKind.NO_RESPONSE, frame_id=0x13),
    ]
    session.stats.update(events)
    dock.on_events(events)
    assert dock._total.text() == "2"
    assert "No response: 1" in dock._error_detail.text()
    names = [dock._table.item(r, 1).text() for r in range(dock._table.rowCount())]  # type: ignore[union-attr]
    assert "Light_Lux" in names
    dock._filter.setText("lux")
    assert dock._table.rowCount() == 1
    dock._filter.setText("")
    dock.clear()
    assert dock._table.rowCount() == 0
    assert dock._total.text() == "0"


def test_trace_clear_also_clears_statistics(qapp: QApplication) -> None:
    window = MainWindow()
    session = open_session(ConnectionRequest(SIM, Role.MASTER, 19200, LinVersion.V2_2, SAMPLE))
    window.set_session(session)
    events = [good(0x30, 10_000, bytes([5, 0, 0]))]
    session.trace.extend(events)
    session.stats.update(events)
    window.events_drained.emit(events)
    assert window.stats_dock._table.rowCount() > 0
    window.trace_dock.clear_button.click()
    assert window.stats_dock._table.rowCount() == 0
    assert window.stats_dock._total.text() == "0"
    window.close()
