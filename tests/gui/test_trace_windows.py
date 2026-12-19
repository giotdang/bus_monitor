"""Phase 4, task 4.5: extra Trace windows share the trace memory, each with its own view."""

from pathlib import Path

from PySide6.QtWidgets import QApplication

from bm_app.workspace import Workspace
from bm_core.config import TraceWindowConfig
from bm_core.types import EventKind, LinEvent
from bm_gui.main_window import MainWindow

from .support import sim_config, sim_network, sim_workspace


def two_lin() -> Workspace:
    return sim_workspace(sim_network(1), sim_network(2, "virtual-1"))


def push(window: MainWindow, events: list[LinEvent]) -> None:
    m = window.measurement
    assert m is not None
    m.trace.extend(events)
    window.events_drained.emit(events)


def ev(t_us: int, network: int, kind: EventKind = EventKind.NO_RESPONSE) -> LinEvent:
    return LinEvent(t_us, kind, 0x21, network=network)


def test_new_trace_window_shows_only_its_networks(qapp: QApplication) -> None:
    window = MainWindow(two_lin())
    extra = window.new_trace_window("Only LIN2", {2})
    assert len(window.trace_docks) == 2
    assert window.trace_docks[0] is window.trace_dock
    push(window, [ev(1, 1), ev(2, 2), ev(3, 1)])
    assert window.trace_dock.scroll_view.model().rowCount() == 3
    assert extra.scroll_view.model().rowCount() == 1
    assert extra.scroll_view.model().index(0, 1).data() == "LIN2"
    dock = window.findChild(type(window.docks["Trace"]), "Trace 2")
    assert dock is not None
    assert dock.windowTitle() == "Only LIN2"
    dock.close()
    assert window.trace_docks == [window.trace_dock]
    window.close()


def test_clear_empties_every_trace_window(qapp: QApplication) -> None:
    window = MainWindow(two_lin())
    extra = window.new_trace_window("Second", None)
    push(window, [ev(1, 1), ev(2, 2)])
    window.measurement.runtime(1).stats.update([ev(1, 1)])  # type: ignore[union-attr]
    extra.clear_button.click()
    for dock in window.trace_docks:
        assert dock.scroll_view.model().rowCount() == 0
        assert dock.fixed_view.model().rowCount() == 0
    assert len(window.measurement.trace) == 0  # type: ignore[union-attr]
    assert window.measurement.runtime(1).stats.snapshot().total_events == 0  # type: ignore[union-attr]
    push(window, [ev(3, 2)])
    assert extra.scroll_view.model().rowCount() == 1
    window.close()


def test_trace_windows_saved_and_restored(qapp: QApplication, tmp_path: Path) -> None:
    window = MainWindow(two_lin())
    extra = window.new_trace_window("Errors on LIN2", {2})
    extra._filter.setText("0x21")
    extra._errors_only.setChecked(True)
    target = tmp_path / "traces.bmcfg"
    window._save_to(target)
    window.close()
    saved = Workspace.open(target).config.traces
    assert saved == (TraceWindowConfig("Errors on LIN2", (2,), "0x21", True),)
    again = MainWindow(Workspace.open(target))
    assert len(again.trace_docks) == 2
    restored = again.trace_docks[1]
    assert restored._filter.text() == "0x21"
    assert restored._errors_only.isChecked()
    assert restored.selected_networks() == frozenset({2})
    again.close()


def test_ring_wrap_does_not_reset_extra_traces(qapp: QApplication) -> None:
    from bm_app.measurement import Measurement

    workspace = Workspace(sim_config(sim_network(1), sim_network(2, "virtual-1")))
    window = MainWindow(workspace)
    small = Measurement(workspace.config, trace_capacity=500)
    small.prepare()
    window._measurement = small
    window._announce_measurement()
    extra = window.new_trace_window("LIN1", {1})
    resets: list[int] = []
    extra.scroll_view.model().modelReset.connect(lambda: resets.append(1))
    window.trace_dock.scroll_view.model().modelReset.connect(lambda: resets.append(1))
    t = 0
    for _ in range(20):  # 2000 events into a ring of 500
        batch = [ev((t := t + 1), 1 + t % 2) for _ in range(100)]
        push(window, batch)
    assert resets == []
    assert window.trace_dock.scroll_view.model().rowCount() == 500
    assert extra.scroll_view.model().rowCount() == 250
    window.close()


def test_extra_trace_object_names_are_unique(qapp: QApplication) -> None:
    window = MainWindow(sim_workspace())
    for title in ("Seat", "Body", "Diag"):
        window.new_trace_window(title, None)
    names = [d.objectName() for d in window._extra_docks]
    window._extra_docks[1].close()
    window.new_trace_window("More", None)
    names = [d.objectName() for d in window._extra_docks]
    window.close()
    assert len(set(names)) == len(names), names
