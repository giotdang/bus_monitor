"""Phase 4, task 4.7: one status label per Active network (MEA-06)."""

from PySide6.QtWidgets import QApplication

from bm_app.measurement import Measurement
from bm_core.network import BusKind, CanParams, ChannelRef, NetworkDef
from bm_core.types import CanEvent, CanEventKind
from bm_gui.status_bar import ERROR, RUNNING, STOPPED, NetworkStatusBar

from .support import sim_config, sim_network


def can_net(nid: int = 3, **kw: object) -> NetworkDef:
    fields: dict[str, object] = {
        "id": nid,
        "name": "Body_CAN",
        "kind": BusKind.CAN,
        "channel": ChannelRef("simulated", f"vcan-status-{nid}"),
        "params": CanParams(),
    }
    fields.update(kw)
    return NetworkDef(**fields)  # type: ignore[arg-type]


def test_label_per_active_network_with_state_color(qapp: QApplication) -> None:
    inactive = sim_network(2, "virtual-1", name="Off", enabled=False)
    m = Measurement(sim_config(sim_network(1, name="Seat_LIN"), inactive))
    m.prepare()
    bar = NetworkStatusBar()
    bar.update_from(m)
    assert set(bar.labels) == {1}
    assert "Seat_LIN" in bar.labels[1].text()
    assert "Master 19200" in bar.labels[1].text()
    assert bar.state(1) == STOPPED
    m.start()
    bar.update_from(m)
    assert bar.state(1) == RUNNING
    m.runtime(1)._on_failure(RuntimeError("cable pulled"))
    bar.update_from(m)
    assert bar.state(1) == ERROR
    assert "cable pulled" in bar.labels[1].toolTip()
    m.stop()
    bar.update_from(Measurement(sim_config()))  # another configuration: labels follow
    assert set(bar.labels) == {1}


def test_failed_network_tooltip_shows_reason(qapp: QApplication) -> None:
    broken = sim_network(2, "x", name="Broken", channel=ChannelRef("nope", "x"))
    m = Measurement(sim_config(sim_network(1), broken))
    report = m.prepare()
    bar = NetworkStatusBar()
    bar.update_from(m, report.failed)
    assert bar.state(2) == ERROR
    assert "nope" in bar.labels[2].toolTip()
    assert bar.state(1) == STOPPED
    assert "Broken" in bar.text()


def test_can_label_shows_frames_per_second_and_load(qapp: QApplication) -> None:
    m = Measurement(sim_config(can_net()))
    m.prepare()
    m.runtime(3).stats.update(
        CanEvent(i * 1000, CanEventKind.FRAME, can_id=0x100, data=bytes(8), network=3)
        for i in range(1001)
    )
    bar = NetworkStatusBar()
    bar.update_from(m)
    text = bar.labels[3].text()
    assert "Body_CAN" in text
    assert "1000 fr/s" in text
    assert "27%" in text  # 1000 x 133.2 bits at 500 kbit/s
