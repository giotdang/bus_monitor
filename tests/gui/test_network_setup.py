"""Phase 4, task 4.2: the Network setup dialog (CANoe-style tree)."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from bm_app.registry import ScanResult
from bm_core.bus import ChannelInfo
from bm_core.config import MeasurementConfig
from bm_core.network import BusKind, CanParams, ChannelRef, LinParams, NetworkDef
from bm_core.types import Role
from bm_gui.network_setup import NetworkSetupDialog

HEADER = 'VERSION ""\n\nBU_: ECU\n\n'


def can_channel(cid: str, *, in_use: bool = False) -> ChannelInfo:
    return ChannelInfo(
        "vector",
        cid,
        f"VN1610 CAN {cid}",
        roles=(),
        in_use=in_use,
        bus_kinds=frozenset({BusKind.CAN}),
        fd_capable=True,
    )


def lin_channel(cid: str) -> ChannelInfo:
    return ChannelInfo("vector", cid, f"VN1611 LIN {cid}")


def fake_scan() -> ScanResult:
    return ScanResult(
        [lin_channel("l1"), lin_channel("l2"), can_channel("c1"), can_channel("c2", in_use=True)]
    )


def body(**kw: object) -> NetworkDef:
    fields: dict[str, object] = {
        "id": 1,
        "name": "Body_CAN",
        "kind": BusKind.CAN,
        "channel": ChannelRef("vector", "c1"),
        "params": CanParams(),
        "databases": ("body.dbc", "body_ext.dbc"),
    }
    fields.update(kw)
    return NetworkDef(**fields)  # type: ignore[arg-type]


def seat() -> NetworkDef:
    return NetworkDef(
        2, "Seat_LIN", BusKind.LIN, ChannelRef("vector", "l1"), LinParams(), ("seat.ldf",)
    )


def dialog(*nets: NetworkDef, running: bool = False) -> NetworkSetupDialog:
    return NetworkSetupDialog(MeasurementConfig(networks=nets), running=running, scan=fake_scan)


def texts(item: object) -> list[str]:
    return [item.child(i).text(0) for i in range(item.childCount())]  # type: ignore[attr-defined]


def files_of(network_item: object) -> list[str]:
    """File names under the Databases node, without the warning mark."""
    return [t.removesuffix(" ⚠") for t in texts(network_item.child(1))]  # type: ignore[attr-defined]


def test_tree_groups_networks_by_type_with_channel_and_databases(qapp: QApplication) -> None:
    d = dialog(body(), seat())
    root = d.tree.topLevelItem(0)
    assert root.text(0) == "Networks"
    assert texts(root) == ["CAN Networks", "LIN Networks"]
    can_group, lin_group = root.child(0), root.child(1)
    assert len(texts(can_group)) == 1
    can = can_group.child(0)
    assert "Body_CAN" in can.text(0)
    assert "VN1610 CAN c1" in can.text(0)
    assert texts(can)[0] == "Channel: VN1610 CAN c1"
    assert texts(can)[1] == "Databases"
    assert files_of(can) == ["body.dbc", "body_ext.dbc"]
    lin = lin_group.child(0)
    assert "Seat_LIN" in lin.text(0)
    assert files_of(lin) == ["seat.ldf"]
    d.close()


def test_add_can_and_lin_then_ok_returns_config(qapp: QApplication) -> None:
    d = dialog()
    can_id = d.add_network(BusKind.CAN)
    d.select_node(can_id, "channel")
    d.choose_channel(ChannelRef("vector", "c1"))
    d.select_node(can_id)
    d.bitrate_combo.setCurrentText("250000")
    d.fd_check.setChecked(True)
    d.data_bitrate_combo.setCurrentText("2000000")
    lin_id = d.add_network(BusKind.LIN)
    d.select_node(lin_id)
    d.role_combo.setCurrentIndex(d.role_combo.findData(Role.SLAVE))
    d.baud_spin.setValue(10400)
    config = d.result_config()
    assert [n.name for n in config.networks] == ["CAN1", "LIN1"]
    can = config.network(can_id)
    assert can.channel == ChannelRef("vector", "c1")
    assert can.params == CanParams(bitrate=250_000, fd=True, data_bitrate=2_000_000)
    lin = config.network(lin_id)
    assert lin.params == LinParams(Role.SLAVE, 10400)
    assert d.ok_button.isEnabled()
    d.close()


def test_channel_used_by_other_network_is_disabled(qapp: QApplication) -> None:
    d = dialog(body(), body(id=3, name="Chassis_CAN", channel=None, databases=()))
    d.select_node(3, "channel")
    index = d.channel_index(ChannelRef("vector", "c1"))
    assert index >= 0
    assert "used by Body_CAN" in d.channel_combo.itemText(index)
    assert not d.channel_combo.model().item(index).isEnabled()  # type: ignore[attr-defined]
    busy = d.channel_index(ChannelRef("vector", "c2"))
    assert "In use" in d.channel_combo.itemText(busy)
    assert d.channel_combo.model().item(busy).isEnabled()  # type: ignore[attr-defined]
    d.close()


def test_lin_fields_only_for_lin_and_can_fields_only_for_can(qapp: QApplication) -> None:
    d = dialog(body(), seat())
    d.show()
    d.select_node(1)
    assert d.can_box.isVisible()
    assert not d.lin_box.isVisible()
    d.select_node(2)
    assert d.lin_box.isVisible()
    assert not d.can_box.isVisible()
    d.close()


def test_bus_params_locked_while_running(qapp: QApplication) -> None:
    d = dialog(body(), running=True)
    d.show()
    assert "Stop the measurement to change bus settings" in d.locked_label.text()
    assert d.locked_label.isVisible()
    d.select_node(1)
    assert not d.can_box.isEnabled()
    assert not d.active_check.isEnabled()
    assert d.name_edit.isEnabled()
    d.select_node(1, "channel")
    assert not d.channel_combo.isEnabled()
    d.select_node(1, "databases")
    assert d.db_add_button.isEnabled()
    d.remove_database("body_ext.dbc")
    assert d.result_config().network(1).databases == ("body.dbc",)
    assert not d.add_can_button.isEnabled()
    d.close()


def test_remove_asks_for_confirmation(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    d = dialog(body(), seat())
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    d.select_node(1)
    d.remove_selected()
    assert [n.id for n in d.result_config().networks] == [1, 2]
    d.remove_selected()
    assert [n.id for n in d.result_config().networks] == [2]
    d.close()


def test_rename_error_blocks_ok(qapp: QApplication) -> None:
    d = dialog(body(), seat())
    d.select_node(1)
    d.name_edit.setText("seat_lin")
    assert "already exists" in d.name_error.text()
    assert not d.ok_button.isEnabled()
    d.name_edit.setText("Body")
    assert d.name_error.text() == ""
    assert d.ok_button.isEnabled()
    assert d.result_config().network(1).name == "Body"
    d.close()


def test_duplicate_id_warning_shown(qapp: QApplication, tmp_path: Path) -> None:
    a = tmp_path / "body.dbc"
    b = tmp_path / "body_ext.dbc"
    msg = 'BO_ 416 M{n}: 8 ECU\n SG_ S : 0|8@1+ (1,0) [0|255] "" Vector__XXX\n\n'
    a.write_text(HEADER + msg.format(n=1), encoding="utf-8")
    b.write_text(HEADER + msg.format(n=2), encoding="utf-8")
    d = dialog(body(databases=(str(a), str(b))))
    d.select_node(1, "databases")
    assert "0x1A0" in d.db_issues_label.text()
    can = d.tree.topLevelItem(0).child(0).child(0)
    files = can.child(1)
    assert any("⚠" in files.child(i).text(0) for i in range(files.childCount()))
    d.close()


# ------------------------------------------------------- Send frames (phase 5)


def test_can_network_has_a_send_frames_button(qapp: QApplication) -> None:
    d = dialog(body(), seat())
    d.select_node(1)
    assert d.send_frames_button.isVisible() or d.send_frames_button.isVisibleTo(d)
    d.select_node(2)
    assert not d.send_frames_button.isVisibleTo(d)


def test_send_frames_button_emits_the_network_id(qapp: QApplication) -> None:
    d = dialog(body())
    seen: list[int] = []
    d.open_can_send.connect(seen.append)
    d.select_node(1)
    d.send_frames_button.click()
    assert seen == [1]
    assert d.result() == NetworkSetupDialog.DialogCode.Accepted
