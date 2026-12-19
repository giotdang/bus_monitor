"""Phase 2, task 2.3: several database files on one network."""

from pathlib import Path

import pytest

from bm_core.db import FrameKey, IssueLevel, LdfDatabase
from bm_core.db.merge import MergedDatabase, load_network_database
from bm_core.network import BusKind, CanParams, ChannelRef, LinParams, NetworkDef

from ..conftest import SAMPLES

HEADER = 'VERSION ""\n\nBU_: ECU\n\n'


def dbc(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text(HEADER + body, encoding="utf-8")
    return str(path)


def msg(frame_id: int, name: str, signal: str = "S") -> str:
    return f'BO_ {frame_id} {name}: 8 ECU\n SG_ {signal} : 0|8@1+ (1,0) [0|255] "" Vector__XXX\n\n'


def can_net(*files: str) -> NetworkDef:
    return NetworkDef(1, "CAN1", BusKind.CAN, ChannelRef("simulated", "c0"), CanParams(), files)


def test_first_file_wins_and_duplicate_is_warned(tmp_path: Path) -> None:
    a = dbc(tmp_path, "body.dbc", msg(0x1A0, "First"))
    b = dbc(tmp_path, "body_ext.dbc", msg(0x1A0, "Second") + msg(0x1A1, "Other"))
    merged = load_network_database(can_net(a, b))
    info = merged.frame(FrameKey(0x1A0))
    assert info is not None
    assert info.name == "First"
    assert merged.frame(FrameKey(0x1A1)) is not None
    warnings = [i for i in merged.issues if i.level is IssueLevel.WARNING]
    assert len(warnings) == 1
    text = str(warnings[0])
    assert "0x1A0" in text
    assert "body.dbc" in text
    assert "body_ext.dbc" in text


def test_standard_and_extended_same_number_do_not_clash(tmp_path: Path) -> None:
    a = dbc(tmp_path, "a.dbc", msg(0x100, "Std"))
    b = dbc(tmp_path, "b.dbc", msg(0x100 | 0x80000000, "Ext"))
    merged = load_network_database(can_net(a, b))
    assert merged.issues == ()
    assert merged.frame(FrameKey(0x100)).name == "Std"  # type: ignore[union-attr]
    assert merged.frame(FrameKey(0x100, True)).name == "Ext"  # type: ignore[union-attr]


def test_broken_file_reported_others_still_decode(tmp_path: Path) -> None:
    good1 = dbc(tmp_path, "good1.dbc", msg(0x10, "One", "A"))
    broken = dbc(tmp_path, "broken.dbc", 'BO_ 32 Bad: 8 ECU\n SG_ X 0|8@1+ (1,0) [0|1] "" E\n')
    good2 = dbc(tmp_path, "good2.dbc", msg(0x30, "Three", "C"))
    merged = load_network_database(can_net(good1, broken, good2))
    errors = [i for i in merged.issues if i.level is IssueLevel.ERROR]
    assert len(errors) == 1
    assert errors[0].line is not None
    assert "broken.dbc" in str(errors[0])
    assert [s.name for s in merged.decode(FrameKey(0x10), bytes(8))] == ["A"]
    assert [s.name for s in merged.decode(FrameKey(0x30), bytes(8))] == ["C"]
    assert len(merged.parts) == 2


def test_missing_file_is_an_error_issue(tmp_path: Path) -> None:
    merged = load_network_database(can_net(str(tmp_path / "gone.dbc")))
    assert [i.level for i in merged.issues] == [IssueLevel.ERROR]
    assert "gone.dbc" in str(merged.issues[0])
    assert merged.frame(FrameKey(1)) is None


def test_order_decides_precedence(tmp_path: Path) -> None:
    a = dbc(tmp_path, "a.dbc", msg(0x1A0, "FromA"))
    b = dbc(tmp_path, "b.dbc", msg(0x1A0, "FromB"))
    assert load_network_database(can_net(a, b)).frame(FrameKey(0x1A0)).name == "FromA"  # type: ignore[union-attr]
    assert load_network_database(can_net(b, a)).frame(FrameKey(0x1A0)).name == "FromB"  # type: ignore[union-attr]


def test_preloaded_ldf_is_reused() -> None:
    path = str(SAMPLES / "demo_lin22.ldf")
    ldf = LdfDatabase.load(path)
    net = NetworkDef(1, "LIN1", BusKind.LIN, ChannelRef("simulated", "v0"), LinParams(), (path,))
    merged = load_network_database(net, preloaded={path: ldf})
    assert merged.parts[0] is ldf
    assert merged.kind is BusKind.LIN
    assert merged.frame(FrameKey(0x30)) is not None


def test_frames_lists_each_key_once(tmp_path: Path) -> None:
    a = dbc(tmp_path, "a.dbc", msg(0x1A0, "First"))
    b = dbc(tmp_path, "b.dbc", msg(0x1A0, "Second") + msg(0x1A1, "Other"))
    merged = MergedDatabase(BusKind.CAN, load_network_database(can_net(a, b)).parts)
    assert sorted(f.name for f in merged.frames()) == ["First", "Other"]


def test_wrong_file_type_is_an_error_issue(tmp_path: Path) -> None:
    good = dbc(tmp_path, "a.dbc", msg(0x10, "One"))
    merged = load_network_database(can_net(str(SAMPLES / "demo_lin22.ldf"), good))
    assert [i.level for i in merged.issues] == [IssueLevel.ERROR]
    assert "demo_lin22.ldf" in str(merged.issues[0])
    assert len(merged.parts) == 1


def test_encode_goes_to_the_file_that_owns_the_frame(tmp_path: Path) -> None:
    a = dbc(tmp_path, "a.dbc", msg(0x1A0, "First", "SA"))
    b = dbc(tmp_path, "b.dbc", msg(0x1A1, "Other", "SB"))
    merged = load_network_database(can_net(a, b))
    data = merged.encode(FrameKey(0x1A1), {"SB": 9})
    assert [s.name for s in merged.decode(FrameKey(0x1A1), data)] == ["SB"]
    assert merged.decode(FrameKey(0x1A1), data)[0].raw == 9


def test_encode_unknown_frame_raises_key_error(tmp_path: Path) -> None:
    merged = load_network_database(can_net(dbc(tmp_path, "a.dbc", msg(0x1A0, "First"))))
    with pytest.raises(KeyError):
        merged.encode(FrameKey(0x200), {})
