"""Task 2.7: Signals & statistics dock and the final window layout (offscreen)."""

from pathlib import Path

from PySide6.QtWidgets import QApplication

from bm_core.bus import ChannelInfo
from bm_core.types import ChecksumModel, Direction, EventKind, LinEvent, Role
from bm_gui.main_window import MainWindow
from bm_gui.stats_dock import StatsDock

from .support import sim_measurement, sim_workspace

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


def good(frame_id: int, t_us: int, data: bytes) -> LinEvent:
    return LinEvent(
        t_us=t_us, kind=EventKind.FRAME, frame_id=frame_id, data=data, checksum=0,
        checksum_model=ChecksumModel.ENHANCED, direction=Direction.RX, network=1,
    )  # fmt: skip


def test_shows_stats_and_signal_values(qapp: QApplication) -> None:
    measurement = sim_measurement(Role.MASTER)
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
    window = MainWindow(sim_workspace())
    measurement = window.measurement
    assert measurement is not None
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
    window = MainWindow(sim_workspace())
    measurement = window.measurement
    assert measurement is not None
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


def test_stats_dock_shows_can_signals_from_dbc(qapp: QApplication) -> None:
    from bm_app.measurement import Measurement
    from bm_core.network import BusKind, CanParams, ChannelRef, NetworkDef
    from bm_core.types import CanEvent, CanEventKind

    from .support import sim_config, sim_network

    dbc = str(SAMPLE.parent / "demo_body.dbc")
    can = NetworkDef(
        3, "Body_CAN", BusKind.CAN, ChannelRef("simulated", "vcan-0"), CanParams(), (dbc,)
    )
    m = Measurement(sim_config(sim_network(1), can))
    m.prepare()
    dock = StatsDock()
    dock.set_measurement(m)
    picker = dock.network_picker.combo
    assert [picker.itemText(i) for i in range(picker.count())] == ["LIN1", "Body_CAN"]
    picker.setCurrentIndex(1)
    data = bytes([0x10, 0x27, 0x5A, 0x01, 0, 0, 0, 0])
    events = [
        CanEvent(1000, CanEventKind.FRAME, can_id=0x1A0, data=data, network=3),
        CanEvent(2000, CanEventKind.ERROR_FRAME, network=3),
        good(0x30, 3000, bytes([5, 0, 0])),  # LIN1: not this dock's network
    ]
    m.runtime(3).stats.update(events[:2])
    dock.on_events(events)
    names = [dock._table.item(r, 1).text() for r in range(dock._table.rowCount())]  # type: ignore[union-attr]
    assert names == ["DoorState", "Speed", "Temp"]
    assert dock._errors.text() == "1"
    assert "Error frames: 1" in dock._error_detail.text()
