"""Task 2.4: Trace dock (offscreen)."""

from pathlib import Path

import pytest
from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtWidgets import QApplication

from bm_app.connection import ConnectionRequest, open_measurement
from bm_core.bus import ChannelInfo
from bm_core.ldf import LdfModel
from bm_core.types import ChecksumModel, Direction, EventKind, LinEvent, LinVersion, Role
from bm_gui.trace_dock import FIXED, SCROLL, TraceDock
from bm_gui.trace_models import HTML_ROLE

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


@pytest.fixture
def dock(qapp: QApplication) -> TraceDock:
    measurement = open_measurement(
        ConnectionRequest(SIM, Role.MASTER, 19200, LinVersion.V2_2, SAMPLE)
    )
    dock = TraceDock()
    dock.set_measurement(measurement)
    return dock


def feed(dock: TraceDock, events: list[LinEvent]) -> None:
    assert dock._measurement is not None
    dock._measurement.trace.extend(events)
    dock.on_events(events)


def good(ldf: LdfModel, name: str, t_us: int, data: bytes | None = None) -> LinEvent:
    frame = ldf.frame(name)
    return LinEvent(
        t_us=t_us, kind=EventKind.FRAME, frame_id=frame.id,
        data=data if data is not None else bytes(frame.length), checksum=1,
        checksum_model=ChecksumModel.ENHANCED, direction=Direction.RX, network=1,
    )  # fmt: skip


def first_frame_name(dock: TraceDock) -> str:
    ldf = dock._measurement.runtime(1).ldf  # type: ignore[union-attr]
    assert ldf is not None
    return next(f.name for f in ldf.frames.values() if f.signals)


def test_events_appear_and_frames_expand_to_signals(dock: TraceDock) -> None:
    ldf = dock._measurement.runtime(1).ldf  # type: ignore[union-attr]
    assert ldf is not None
    name = first_frame_name(dock)
    feed(dock, [good(ldf, name, 1000), good(ldf, name, 2000)])
    model = dock.scroll_view.model()
    assert model.rowCount() == 2
    top = model.index(0, 0)
    assert model.hasChildren(top)
    child = model.index(0, 3, top)
    assert child.isValid()
    assert model.data(child) == ldf.frame(name).signals[0].signal.name
    assert model.parent(child) == top


def test_error_frame_has_no_signal_children(dock: TraceDock) -> None:
    feed(dock, [LinEvent(t_us=5, kind=EventKind.NO_RESPONSE, frame_id=0x13)])
    model = dock.scroll_view.model()
    assert not model.hasChildren(model.index(0, 0))
    assert model.data(model.index(0, 0), Qt.ItemDataRole.BackgroundRole) is not None


def test_filter_by_signal_name(dock: TraceDock) -> None:
    ldf = dock._measurement.runtime(1).ldf  # type: ignore[union-attr]
    assert ldf is not None
    frames = [f for f in ldf.frames.values() if f.signals][:2]
    feed(dock, [good(ldf, f.name, 1000 * (i + 1)) for i, f in enumerate(frames)])
    assert dock.scroll_view.model().rowCount() == 2
    dock._filter.setText(frames[0].signals[0].signal.name)
    assert dock.scroll_view.model().rowCount() >= 1
    dock._filter.setText("no_such_signal")
    assert dock.scroll_view.model().rowCount() == 0


def test_fixed_mode_one_row_per_id_updated_in_place(dock: TraceDock) -> None:
    ldf = dock._measurement.runtime(1).ldf  # type: ignore[union-attr]
    assert ldf is not None
    name = first_frame_name(dock)
    length = ldf.frame(name).length
    dock._fixed_button.click()
    assert dock.mode == FIXED
    feed(
        dock,
        [
            good(ldf, name, 0, bytes(length)),
            good(ldf, name, 10_000, bytes([1]) + bytes(length - 1)),
        ],
    )
    model = dock.fixed_view.model()
    assert model.rowCount() == 1
    assert model.data(model.index(0, 3)) == "2"  # count
    assert model.data(model.index(0, 4)).startswith("10.0")  # cycle
    html = model.data(model.index(0, 5), HTML_ROLE)
    assert "background-color" in html  # byte 0 changed


def test_clear_empties_everything_and_frees_trace(dock: TraceDock) -> None:
    ldf = dock._measurement.runtime(1).ldf  # type: ignore[union-attr]
    assert ldf is not None
    measurement = dock._measurement
    assert measurement is not None
    name = first_frame_name(dock)
    feed(dock, [good(ldf, name, 1000)])
    dock.clear()
    assert dock.scroll_view.model().rowCount() == 0
    assert dock.fixed_view.model().rowCount() == 0
    assert len(measurement.trace) == 0
    assert measurement.runtime(1).stats.snapshot().total_events == 0
    # new events show up again after Clear
    feed(dock, [good(ldf, name, 2000)])
    assert dock.scroll_view.model().rowCount() == 1


def test_modes_switch_views(dock: TraceDock) -> None:
    assert dock.mode == SCROLL
    dock._fixed_button.click()
    assert dock.mode == FIXED
    dock._scroll_button.click()
    assert dock.mode == SCROLL


def test_decoded_checkbox_hides_column(dock: TraceDock) -> None:
    dock._decoded.setChecked(False)
    assert dock.scroll_view.isColumnHidden(7)
    dock._decoded.setChecked(True)
    assert not dock.scroll_view.isColumnHidden(7)
    assert QModelIndex().isValid() is False


def test_full_ring_refresh_is_incremental(qapp: QApplication) -> None:
    from bm_core.trace_store import TraceStore
    from bm_gui.trace_models import ScrollModel

    store = TraceStore(1000)
    model = ScrollModel(store, {})
    resets: list[int] = []
    model.modelReset.connect(lambda: resets.append(1))
    t = 0
    for _ in range(50):  # 5000 events in batches of 100
        store.extend(
            LinEvent(t_us=(t := t + 1), kind=EventKind.NO_RESPONSE, frame_id=0x10)
            for _ in range(100)
        )
        model.refresh()
        assert model.rowCount() == min(t, 1000)
    assert resets == []
    assert model.index(0, 0).data() == "0.004001"  # oldest held: event 4001 (t_us 4001)
