"""Task 2.7: Signals & statistics dock and the final window layout (offscreen)."""

from pathlib import Path

from PySide6.QtWidgets import QApplication

from bm_app.connection import ConnectionRequest, open_measurement
from bm_core.bus import ChannelInfo
from bm_core.types import ChecksumModel, Direction, EventKind, LinEvent, LinVersion, Role
from bm_gui.main_window import MainWindow
from bm_gui.stats_dock import StatsDock

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


def good(frame_id: int, t_us: int, data: bytes) -> LinEvent:
    return LinEvent(
        t_us=t_us, kind=EventKind.FRAME, frame_id=frame_id, data=data, checksum=0,
        checksum_model=ChecksumModel.ENHANCED, direction=Direction.RX, network=1,
    )  # fmt: skip


def test_shows_stats_and_signal_values(qapp: QApplication) -> None:
    measurement = open_measurement(
        ConnectionRequest(SIM, Role.MASTER, 19200, LinVersion.V2_2, SAMPLE)
    )
    runtime = measurement.runtime(1)
    dock = StatsDock()
    dock.set_runtime(runtime)
    events = [
        good(0x30, 10_000, bytes([5, 0, 0])),
        LinEvent(t_us=20_000, kind=EventKind.NO_RESPONSE, frame_id=0x13),
    ]
    runtime.stats.update(events)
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
    measurement = open_measurement(
        ConnectionRequest(SIM, Role.MASTER, 19200, LinVersion.V2_2, SAMPLE)
    )
    window.set_measurement(measurement)
    events = [good(0x30, 10_000, bytes([5, 0, 0]))]
    measurement.trace.extend(events)
    measurement.runtime(1).stats.update(events)
    window.events_drained.emit(events)
    assert window.stats_dock._table.rowCount() > 0
    window.trace_dock.clear_button.click()
    assert window.stats_dock._table.rowCount() == 0
    assert window.stats_dock._total.text() == "0"
    window.close()


def test_reload_reaches_signals_and_fixed_mode(qapp: QApplication, tmp_path: Path) -> None:
    import re

    renamed = tmp_path / "renamed.ldf"
    renamed.write_text(
        re.sub(r"\bLight_Lux\b", "Lux_B", SAMPLE.read_text(encoding="utf-8")), encoding="utf-8"
    )
    window = MainWindow()
    measurement = open_measurement(
        ConnectionRequest(SIM, Role.MASTER, 19200, LinVersion.V2_2, SAMPLE)
    )
    window.set_measurement(measurement)
    measurement.set_network_databases(1, (str(renamed),))
    events = [good(0x30, 10_000, bytes([5, 0, 0]))]
    measurement.trace.extend(events)
    window.events_drained.emit(events)
    names = [
        window.stats_dock._table.item(r, 1).text()  # type: ignore[union-attr]
        for r in range(window.stats_dock._table.rowCount())
    ]
    assert "Lux_B" in names
    assert "Light_Lux" not in names
    fixed = window.trace_dock._fixed
    assert fixed.top_signals(0)[0].name == "Lux_B"
    window.close()
