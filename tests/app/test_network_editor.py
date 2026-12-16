"""Phase 4, task 4.1: NetworkEditor, the Qt-free logic behind Network setup."""

from pathlib import Path

import pytest

from bm_app.network_editor import ChannelChoice, EditorError, NetworkEditor
from bm_app.registry import ScanResult
from bm_core.bus import ChannelInfo
from bm_core.config import MeasurementConfig
from bm_core.network import BusKind, CanParams, ChannelRef, LinParams, NetworkDef

HEADER = 'VERSION ""\n\nBU_: ECU\n\n'


def msg(frame_id: int, name: str) -> str:
    return f'BO_ {frame_id} {name}: 8 ECU\n SG_ S : 0|8@1+ (1,0) [0|255] "" Vector__XXX\n\n'


def can_channel(cid: str, *, fd: bool = True, in_use: bool = False) -> ChannelInfo:
    return ChannelInfo(
        "vector",
        cid,
        f"VN1610 {cid}",
        roles=(),
        in_use=in_use,
        bus_kinds=frozenset({BusKind.CAN}),
        fd_capable=fd,
    )


def lin_channel(cid: str) -> ChannelInfo:
    return ChannelInfo("vector", cid, f"VN1611 {cid}")


def net(nid: int, name: str, kind: BusKind = BusKind.CAN, **kw: object) -> NetworkDef:
    fields: dict[str, object] = {
        "id": nid,
        "name": name,
        "kind": kind,
        "channel": None,
        "params": CanParams() if kind is BusKind.CAN else LinParams(),
    }
    fields.update(kw)
    return NetworkDef(**fields)  # type: ignore[arg-type]


def editor(*nets: NetworkDef, running: bool = False) -> NetworkEditor:
    return NetworkEditor(MeasurementConfig(networks=nets), running=running)


def test_add_gives_unique_default_names() -> None:
    ed = editor()
    first = ed.add(BusKind.CAN)
    second = ed.add(BusKind.CAN)
    assert [n.name for n in ed.config.networks] == ["CAN1", "CAN2"]
    assert (first, second) == (1, 2)
    assert ed.config.network(first).channel is None
    assert isinstance(ed.config.network(first).params, CanParams)
    ed2 = editor(net(4, "can1"))
    nid = ed2.add(BusKind.CAN)
    assert nid == 5
    assert ed2.config.network(nid).name == "CAN2"
    lin = ed2.add(BusKind.LIN)
    assert ed2.config.network(lin).name == "LIN1"
    assert isinstance(ed2.config.network(lin).params, LinParams)


def test_rename_rejects_empty_and_case_insensitive_duplicates() -> None:
    ed = editor(net(1, "Body"), net(2, "Chassis"))
    with pytest.raises(EditorError, match="empty"):
        ed.rename(1, "  ")
    with pytest.raises(EditorError, match="already"):
        ed.rename(1, "CHASSIS")
    ed.rename(1, "body")  # its own name in another case is fine
    ed.rename(1, " Powertrain ")
    assert ed.config.network(1).name == "Powertrain"


def test_duplicate_has_no_channel_and_keeps_databases() -> None:
    original = net(1, "Body", channel=ChannelRef("vector", "1"), databases=("a.dbc", "b.dbc"))
    ed = editor(original, net(2, "Body copy"))
    nid = ed.duplicate(1)
    copy = ed.config.network(nid)
    assert copy.channel is None
    assert copy.databases == ("a.dbc", "b.dbc")
    assert copy.name == "Body copy 2"
    assert copy.params == original.params
    assert nid == 3


def test_one_channel_per_network() -> None:
    ref = ChannelRef("vector", "1")
    ed = editor(net(1, "Body", channel=ref), net(2, "Chassis"))
    with pytest.raises(EditorError, match="Body"):
        ed.set_channel(2, ref)
    assert ed.config.network(2).channel is None
    ed.set_channel(1, None)
    ed.set_channel(2, ref)
    assert ed.config.network(2).channel == ref


def test_channel_choices_mark_used_in_use_and_missing() -> None:
    gone = ChannelRef("vector", "9")
    ed = editor(
        net(1, "Body", channel=ChannelRef("vector", "1")),
        net(2, "Chassis", channel=gone, params=CanParams(fd=True, data_bitrate=2_000_000)),
    )
    scan = ScanResult(
        [
            can_channel("1"),
            can_channel("2", in_use=True),
            can_channel("3", fd=False),
            lin_channel("4"),
        ]
    )
    choices = ed.channel_choices(2, scan)
    assert [c.ref.channel_id for c in choices] == ["9", "1", "2", "3"]  # no LIN channel
    by_id = {c.ref.channel_id: c for c in choices}
    assert by_id["9"] == ChannelChoice(gone, "vector 9", True, "(not found)")
    assert not by_id["1"].enabled
    assert by_id["1"].note == "used by Body"
    assert by_id["2"].enabled
    assert by_id["2"].note == "In use"
    assert by_id["3"].enabled
    assert by_id["3"].note == "no CAN FD"
    assert by_id["3"].label == "VN1610 3"
    # Saving keeps the missing channel
    assert ed.config.network(2).channel == gone


def test_bus_settings_locked_while_running_databases_allowed() -> None:
    ed = editor(net(1, "Body"), running=True)
    locked = "Stop the measurement to change bus settings"
    for action in (
        lambda: ed.add(BusKind.LIN),
        lambda: ed.remove(1),
        lambda: ed.duplicate(1),
        lambda: ed.set_channel(1, ChannelRef("vector", "1")),
        lambda: ed.set_params(1, CanParams(bitrate=250_000)),
        lambda: ed.set_active(1, False),
    ):
        with pytest.raises(EditorError, match=locked):
            action()
    ed.rename(1, "Body2")
    ed.set_databases(1, ("x.dbc",))
    assert ed.config.network(1).databases == ("x.dbc",)
    assert ed.config.network(1).name == "Body2"


def test_set_params_and_active_and_remove() -> None:
    ed = editor(net(1, "Body"), net(2, "Chassis"))
    ed.set_params(1, CanParams(bitrate=250_000))
    assert ed.config.network(1).params == CanParams(bitrate=250_000)
    with pytest.raises(EditorError, match="is a CAN network"):
        ed.set_params(1, LinParams())
    ed.set_active(2, False)
    assert not ed.config.network(2).enabled
    ed.remove(1)
    assert [n.id for n in ed.config.networks] == [2]


def test_problems_list_active_network_without_channel() -> None:
    ed = editor(net(1, "Body"), net(2, "Chassis", enabled=False))
    assert ed.problems() == ["Body: no channel assigned"]


def test_database_issues_report_duplicate_ids(tmp_path: Path) -> None:
    a = tmp_path / "body.dbc"
    b = tmp_path / "body_ext.dbc"
    a.write_text(HEADER + msg(0x1A0, "First"), encoding="utf-8")
    b.write_text(HEADER + msg(0x1A0, "Second"), encoding="utf-8")
    ed = editor(net(1, "Body", databases=(str(a), str(b))))
    text = "\n".join(str(i) for i in ed.database_issues(1))
    assert "0x1A0" in text
    assert "body.dbc" in text
    assert "body_ext.dbc" in text


def test_channel_active_on_bus_is_noted() -> None:
    ed = editor(net(1, "Body"))
    busy = ChannelInfo(
        "vector", "5", "VN1610 5", roles=(), active=True,
        bus_kinds=frozenset({BusKind.CAN}), fd_capable=True,
    )  # fmt: skip
    (choice,) = ed.channel_choices(1, ScanResult([busy]))
    assert choice.enabled
    assert choice.note == "Active on bus"
