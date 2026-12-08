"""Task 1.2: LDF model and loader."""

import time
from pathlib import Path

import pytest

from lin_core.ldf import FrameKind, IssueSeverity, LdfModel, load_ldf
from lin_core.types import ChecksumModel, LinVersion

from .ldf_text import generated_ldf, write_ldf


@pytest.fixture
def model(demo_ldf_path: Path) -> LdfModel:
    result = load_ldf(demo_ldf_path)
    assert result.ok, result.issues
    assert result.issues == ()
    assert result.model is not None
    return result.model


def test_header(model: LdfModel) -> None:
    assert model.version is LinVersion.V2_2
    assert model.baudrate == 19200
    assert model.channel == "DemoLIN"


def test_nodes(model: LdfModel) -> None:
    assert model.master.name == "MasterECU"
    assert model.master.timebase_ms == 5.0
    assert model.master.jitter_ms == 0.1
    assert [s.name for s in model.slaves] == ["SeatCtrl", "LightSensor"]
    seat = model.slaves[0]
    assert seat.configured_nad == 0x01
    assert seat.protocol is LinVersion.V2_2
    assert seat.response_error == "Seat_RespErr"
    assert model.node_names == ("MasterECU", "SeatCtrl", "LightSensor")


def test_counts(model: LdfModel) -> None:
    unconditional = [f for f in model.frames.values() if f.kind is FrameKind.UNCONDITIONAL]
    diagnostic = [f for f in model.frames.values() if f.kind is FrameKind.DIAGNOSTIC]
    assert len(unconditional) == 6
    assert sorted(f.id for f in diagnostic) == [0x3C, 0x3D]
    assert len(model.signals) == 13 + 16  # 13 signals + 16 diagnostic signals
    assert set(model.schedules) == {"NormalTable", "FastSeat", "DiagTable"}


def test_frame_lookup_by_id_and_name(model: LdfModel) -> None:
    frame = model.frame("SeatStatus")
    assert frame is model.frame(0x20)
    assert frame.length == 4
    assert frame.publisher == "SeatCtrl"
    assert [(p.offset, p.signal.name) for p in frame.signals] == [
        (0, "Seat_Position"),
        (16, "Seat_Motor"),
        (18, "Seat_Error"),
        (19, "Seat_RespErr"),
    ]
    with pytest.raises(KeyError):
        model.frame("Nope")


def test_diagnostic_frame_publishers(model: LdfModel) -> None:
    assert model.frame(0x3C).publisher == "MasterECU"
    assert model.frame(0x3D).publisher is None
    assert model.frame(0x3C).length == 8


def test_signal_details_and_encoding(model: LdfModel) -> None:
    sig = model.signal("Seat_Position")
    assert sig.width == 16
    assert sig.init == 65535
    assert sig.publisher == "SeatCtrl"
    assert sig.subscribers == ("MasterECU",)
    assert sig.encoding is not None
    (phys,) = sig.encoding.physical
    assert (phys.raw_min, phys.raw_max, phys.scale, phys.offset, phys.unit) == (
        0,
        65534,
        0.1,
        0.0,
        "mm",
    )
    assert [(v.raw, v.text) for v in sig.encoding.logical] == [(65535, "Invalid")]
    assert model.signal("Seat_Error").encoding is None


def test_frames_published_by(model: LdfModel) -> None:
    assert [f.name for f in model.frames_published_by("MasterECU")] == [
        "MasterCmd",
        "SeatTarget",
        "LightConfig",
        "MasterReq",
    ]
    assert [f.name for f in model.frames_published_by("LightSensor")] == ["LightValue"]


def test_schedules(model: LdfModel) -> None:
    fast = model.schedules["FastSeat"]
    assert [(s.frame_id, s.delay_ms, s.label) for s in fast.slots] == [
        (0x10, 10.0, "MasterCmd"),
        (0x20, 5.0, "SeatStatus"),
        (0x11, 10.0, "SeatTarget"),
        (0x20, 5.0, "SeatStatus"),
    ]
    assert fast.cycle_ms == 30.0
    diag = model.schedules["DiagTable"]
    assert [(s.frame_id, s.label) for s in diag.slots] == [(0x3C, "MasterReq"), (0x3D, "SlaveResp")]


def test_checksum_model(model: LdfModel) -> None:
    assert model.checksum_model(0x10) is ChecksumModel.ENHANCED
    assert model.checksum_model(0x3C) is ChecksumModel.CLASSIC


def test_model_mappings_are_read_only(model: LdfModel) -> None:
    with pytest.raises(TypeError):
        model.frames[0x01] = model.frame(0x10)  # type: ignore[index]


def test_missing_file(tmp_path: Path) -> None:
    result = load_ldf(tmp_path / "none.ldf")
    assert not result.ok
    assert "not found" in result.errors[0].message


def test_syntax_error_reports_line_and_column(tmp_path: Path) -> None:
    path = write_ldf(tmp_path / "bad.ldf", "Nodes {\n  Master: M, 5 ms, 0.1 ms\n  Slaves: S;\n}\n")
    result = load_ldf(path)
    assert result.model is None
    (issue,) = result.issues
    assert issue.severity is IssueSeverity.ERROR
    assert issue.line == 7  # 4 header lines + "Nodes {" + Master line + Slaves line
    assert issue.column == 3
    assert str(issue).startswith("error: line 7:")


def test_semantic_error_is_reported_not_raised(tmp_path: Path) -> None:
    body = (
        "Nodes {\n  Master: M, 5 ms, 0.1 ms;\n  Slaves: S;\n}\n"
        "Signals {\n  A: 8, 0, M, S;\n}\n"
        "Frames {\n  F: 0x01, M, 1 {\n    Undefined, 0;\n  }\n}\n"
    )
    result = load_ldf(write_ldf(tmp_path / "sem.ldf", body))
    assert not result.ok
    assert result.errors


def test_overlapping_signals_are_an_error(tmp_path: Path) -> None:
    body = (
        "Nodes {\n  Master: M, 5 ms, 0.1 ms;\n  Slaves: S;\n}\n"
        "Signals {\n  A: 8, 0, M, S;\n  B: 8, 0, M, S;\n}\n"
        "Frames {\n  F: 0x01, M, 2 {\n    A, 0;\n    B, 4;\n  }\n}\n"
    )
    result = load_ldf(write_ldf(tmp_path / "overlap.ldf", body))
    assert not result.ok
    assert "overlapping" in result.errors[0].message


def test_timebase_warning(tmp_path: Path) -> None:
    body = (
        "Nodes {\n  Master: M, 5 ms, 0.1 ms;\n  Slaves: S;\n}\n"
        "Signals {\n  A: 8, 0, M, S;\n  B: 8, 0, S, M;\n}\n"
        "Frames {\n  F: 0x01, M, 1 {\n    A, 0;\n  }\n  G: 0x02, S, 1 {\n    B, 0;\n  }\n}\n"
        "Schedule_tables {\n  T {\n    F delay 7 ms;\n    G delay 10 ms;\n  }\n}\n"
    )
    result = load_ldf(write_ldf(tmp_path / "warn.ldf", body))
    assert result.ok, result.issues
    assert result.model is not None
    assert result.model.version is LinVersion.V1_3
    assert result.model.checksum_model(0x01) is ChecksumModel.CLASSIC
    messages = [i.message for i in result.warnings]
    assert len(messages) == 1
    assert "7.0 ms" in messages[0]
    assert "timebase" in messages[0]


def test_load_500_signals_under_one_second(tmp_path: Path) -> None:
    # NFR-07: an LDF with 504 signals (63 frames x 8) loads in under 1 s.
    path = write_ldf(tmp_path / "big.ldf", generated_ldf(63, 8))
    start = time.perf_counter()
    result = load_ldf(path)
    elapsed = time.perf_counter() - start
    assert result.ok, result.issues
    assert result.model is not None
    assert len(result.model.signals) == 504
    assert elapsed < 1.0, f"took {elapsed:.2f} s"


def test_wrong_encoding_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "latin1.ldf"
    path.write_bytes(b"/* Gr\xfc\xdfe */\n" + (tmp_path / "x").name.encode())
    result = load_ldf(path, encoding="utf-8")
    assert not result.ok
    assert "decode" in result.errors[0].message
