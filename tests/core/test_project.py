"""Task 1.9: project file."""

import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from lin_core.project import (
    SCHEMA_VERSION,
    FilterConfig,
    LogConfig,
    ProjectConfig,
    ProjectError,
    ResponseConfig,
    from_dict,
    load_project,
    save_project,
    to_dict,
)
from lin_core.types import ChecksumModel, Direction, EventKind, Fault, LinVersion, Role

FULL = ProjectConfig(
    backend="vector",
    channel="VN1611 #1234 LIN1",
    role=Role.SLAVE,
    baudrate=9600,
    version=LinVersion.V2_2,
    ldf_path="ldf/car.ldf",
    simulated_nodes=("SeatCtrl", "LightSensor"),
    schedule="NormalTable",
    responses=(
        ResponseConfig(0x20, bytes([0xD2, 0x04, 0x01, 0x00])),
        ResponseConfig(
            0x21, b"\x50", ChecksumModel.CLASSIC, enabled=False, fault=Fault.NO_RESPONSE
        ),
    ),
    filter=FilterConfig(
        frame_ids=(0x10, 0x20),
        kinds=(EventKind.FRAME, EventKind.NO_RESPONSE),
        direction=Direction.RX,
        errors_only=True,
        text="seat",
    ),
    log=LogConfig(enabled=True, format="csv", directory="logs", split_mb=50),
    window_state="AAECAw==",
)


def test_defaults_describe_a_ready_to_use_simulation() -> None:
    project = ProjectConfig()
    assert (project.backend, project.role, project.baudrate) == ("simulated", Role.MASTER, 19200)
    assert project.bus_config().version is LinVersion.V2_1


def test_full_roundtrip_through_a_file(tmp_path: Path) -> None:
    path = tmp_path / "demo.linproj"
    save_project(path, FULL)
    assert load_project(path) == FULL
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == SCHEMA_VERSION
    assert saved["role"] == "SLAVE"
    assert saved["responses"][0]["data"] == "d2 04 01 00"


def test_empty_object_gives_defaults() -> None:
    assert from_dict({}) == ProjectConfig()
    assert from_dict({"schema_version": 1}) == ProjectConfig()


def test_missing_fields_use_defaults_and_unknown_fields_are_ignored() -> None:
    project = from_dict(
        {
            "schema_version": 1,
            "role": "SLAVE",
            "future_feature": {"a": 1},
            "filter": {"errors_only": True, "something_new": 5},
            "responses": [{"frame_id": 5, "data": "01"}],
        }
    )
    assert project.role is Role.SLAVE
    assert project.baudrate == 19200
    assert project.filter == FilterConfig(errors_only=True)
    assert project.responses == (ResponseConfig(5, b"\x01"),)


def test_resolves_relative_ldf_next_to_the_project(tmp_path: Path) -> None:
    project = ProjectConfig(ldf_path="ldf/car.ldf")
    assert project.resolve_ldf_path(tmp_path / "p.linproj") == (tmp_path / "ldf" / "car.ldf")
    absolute = tmp_path / "other" / "x.ldf"
    assert ProjectConfig(ldf_path=str(absolute)).resolve_ldf_path(tmp_path / "p") == absolute
    assert ProjectConfig().resolve_ldf_path(tmp_path / "p") is None


def test_absolute_ldf_inside_project_folder_is_stored_relative(tmp_path: Path) -> None:
    (tmp_path / "ldf").mkdir()
    ldf = tmp_path / "ldf" / "car.ldf"
    ldf.write_text("x")
    path = tmp_path / "p.linproj"
    save_project(path, ProjectConfig(ldf_path=str(ldf)))
    assert json.loads(path.read_text())["ldf_path"] == "ldf/car.ldf"
    outside = tmp_path.parent / "elsewhere.ldf"
    save_project(path, ProjectConfig(ldf_path=str(outside)))
    assert json.loads(path.read_text())["ldf_path"] == str(outside)


def test_save_is_atomic_and_creates_folders(tmp_path: Path) -> None:
    path = tmp_path / "new" / "folder" / "p.linproj"
    save_project(path, ProjectConfig())
    assert [p.name for p in path.parent.iterdir()] == ["p.linproj"]  # no temp file left
    original = path.read_text()

    bad = ProjectConfig(window_state=object())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        save_project(path, bad)
    assert path.read_text() == original
    assert [p.name for p in path.parent.iterdir()] == ["p.linproj"]


def test_failed_replace_leaves_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "p.linproj"
    save_project(path, ProjectConfig(channel="before"))

    def broken_replace(src: object, dst: object) -> None:
        raise OSError("disk went away")

    monkeypatch.setattr("lin_core.project.os.replace", broken_replace)
    with pytest.raises(OSError, match="disk went away"):
        save_project(path, ProjectConfig(channel="after"))
    monkeypatch.undo()
    assert load_project(path).channel == "before"
    assert [p.name for p in tmp_path.iterdir()] == ["p.linproj"]


def test_filter_config_converts_to_trace_filter() -> None:
    config = FilterConfig(
        frame_ids=(1, 2), kinds=(EventKind.FRAME,), direction=Direction.TX, errors_only=True
    )
    trace_filter = config.to_trace_filter()
    assert trace_filter.frame_ids == {1, 2}
    assert trace_filter.kinds == {EventKind.FRAME}
    assert trace_filter.direction is Direction.TX
    assert trace_filter.errors_only


@pytest.mark.parametrize(
    ("doc", "message"),
    [
        ({"schema_version": 2}, "newer version"),
        ({"schema_version": 0}, "1 or more"),
        ({"schema_version": "1"}, "schema_version: expected int"),
        ({"role": "BOSS"}, r"role: 'BOSS' is not one of MASTER, SLAVE"),
        ({"role": 1}, "role: 1 is not one of"),
        ({"baudrate": 5}, "baudrate: must be 1000..20000"),
        ({"baudrate": True}, "baudrate: expected int"),
        ({"version": "3.1"}, "version: unsupported LIN version"),
        ({"channel": 5}, "channel: expected str"),
        ({"simulated_nodes": "SeatCtrl"}, "simulated_nodes: expected a list"),
        ({"simulated_nodes": [1]}, "simulated_nodes: expected a list of strings"),
        ({"filter": 3}, "filter: expected an object"),
        ({"filter": {"frame_ids": [64]}}, "filter.frame_ids: frame ids must be 0..63"),
        ({"filter": {"kinds": ["FRAME", "OOPS"]}}, "filter.kinds: 'OOPS'"),
        ({"filter": {"direction": "SIDEWAYS"}}, "filter.direction: 'SIDEWAYS'"),
        ({"filter": {"errors_only": 1}}, "filter.errors_only: expected bool"),
        ({"log": {"format": "blf"}}, "log.format: must be one of asc, csv"),
        ({"responses": [{"data": "01"}]}, "responses[].frame_id: must be 0..63"),
        ({"responses": [{"frame_id": 1, "data": "zz"}]}, "responses[].data: not hex"),
        ({"responses": [{"frame_id": 1, "data": ""}]}, "responses[].data: needs 1..8"),
        ({"responses": [{"frame_id": 1, "data": "00 " * 9}]}, "responses[].data: needs 1..8"),
        ({"responses": [{"frame_id": 1, "data": "01", "fault": "BAD"}]}, "responses[].fault"),
        (
            {"responses": [{"frame_id": 1, "data": "01"}, {"frame_id": 1, "data": "02"}]},
            "appears twice",
        ),
        ({"responses": {"a": 1}}, "responses: expected a list"),
        ([1, 2], "project: expected an object"),
    ],
)
def test_invalid_documents_name_the_problem(doc: Any, message: str) -> None:
    with pytest.raises(ProjectError, match=message.replace("[", r"\[").replace("]", r"\]")):
        from_dict(doc)


def test_file_errors(tmp_path: Path) -> None:
    with pytest.raises(ProjectError, match="cannot read"):
        load_project(tmp_path / "missing.linproj")
    broken = tmp_path / "broken.linproj"
    broken.write_text('{"role": ', encoding="utf-8")
    with pytest.raises(ProjectError, match=r"not valid JSON \(line 1\)"):
        load_project(broken)
    binary = tmp_path / "binary.linproj"
    binary.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ProjectError, match="not UTF-8"):
        load_project(binary)


def test_unicode_survives(tmp_path: Path) -> None:
    project = ProjectConfig(channel="Kênh LIN số 1", log=LogConfig(directory="Nhật ký"))
    path = tmp_path / "p.linproj"
    save_project(path, project)
    assert "Kênh LIN số 1" in path.read_text(encoding="utf-8")
    assert load_project(path) == project


# ----------------------------------------------------------------- property


responses = st.builds(
    ResponseConfig,
    frame_id=st.integers(0, 0x3F),
    data=st.binary(min_size=1, max_size=8),
    checksum=st.none() | st.sampled_from(ChecksumModel),
    enabled=st.booleans(),
    fault=st.none() | st.sampled_from(Fault),
)

projects = st.builds(
    ProjectConfig,
    backend=st.sampled_from(["simulated", "replay", "vector"]),
    channel=st.text(max_size=20),
    role=st.sampled_from(Role),
    baudrate=st.integers(1000, 20000),
    version=st.sampled_from(LinVersion),
    ldf_path=st.none() | st.text(min_size=1, max_size=20),
    simulated_nodes=st.lists(st.text(min_size=1, max_size=10), max_size=4).map(tuple),
    schedule=st.none() | st.text(max_size=10),
    responses=st.lists(responses, max_size=6, unique_by=lambda r: r.frame_id).map(tuple),
    filter=st.builds(
        FilterConfig,
        frame_ids=st.lists(st.integers(0, 0x3F), max_size=5).map(tuple),
        kinds=st.lists(st.sampled_from(EventKind), max_size=4).map(tuple),
        direction=st.none() | st.sampled_from(Direction),
        errors_only=st.booleans(),
        text=st.text(max_size=10),
    ),
    log=st.builds(
        LogConfig,
        enabled=st.booleans(),
        format=st.sampled_from(["asc", "csv"]),
        directory=st.text(max_size=10),
        split_mb=st.integers(0, 1000),
    ),
    window_state=st.none() | st.text(max_size=20),
)


@given(projects)
def test_roundtrip_property(project: ProjectConfig) -> None:
    assert from_dict(json.loads(json.dumps(to_dict(project)))) == project
