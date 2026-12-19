"""Phase 1, task 1.5: the .bmcfg measurement configuration file."""

import json
from pathlib import Path

import pytest

from bm_core.config import (
    CanSendRow,
    ConfigError,
    LinNetworkState,
    MeasurementConfig,
    TraceWindowConfig,
    load_config,
    save_config,
)
from bm_core.network import BusKind, CanParams, ChannelRef, LinParams, NetworkDef
from bm_core.project import ProjectConfig, ResponseConfig, save_project
from bm_core.types import ChecksumModel, LinVersion, Role


def outside_db(base: Path) -> str:
    """An absolute path outside the config folder (with a drive letter on Windows)."""
    return str(Path(base.anchor) / "elsewhere" / "ext.dbc")


def full_config(base: Path) -> MeasurementConfig:
    can = NetworkDef(
        id=1,
        name="Body_CAN",
        kind=BusKind.CAN,
        channel=ChannelRef("vector", "57:0:0"),
        params=CanParams(bitrate=500_000, fd=True, data_bitrate=2_000_000, sample_point=0.8),
        databases=(str(base / "db" / "body.dbc"), outside_db(base)),
    )
    lin = NetworkDef(
        id=2,
        name="Seat_LIN",
        kind=BusKind.LIN,
        channel=ChannelRef("vector", "59:0:1"),
        params=LinParams(Role.SLAVE, 10417, LinVersion.V2_1),
        databases=(str(base / "seat.ldf"),),
        enabled=False,
    )
    return MeasurementConfig(
        networks=(can, lin),
        lin_state={
            2: LinNetworkState(
                responses=(ResponseConfig(0x21, b"\x01\x02", ChecksumModel.CLASSIC, False),),
                simulated_nodes=("Seat",),
                schedule="Normal",
            )
        },
        can_send={
            1: (
                CanSendRow(
                    name="BCM_1",
                    can_id=0x18DAF110,
                    extended=True,
                    fd=True,
                    brs=True,
                    data=bytes(12),
                    cycle_ms=100,
                    enabled=True,
                ),
            )
        },
        traces=(TraceWindowConfig("Trace 2", networks=(2,), text="seat", errors_only=True),),
        window_state="AAAA",
    )


def test_roundtrip_two_networks(tmp_path: Path) -> None:
    original = full_config(tmp_path)
    path = tmp_path / "bench.bmcfg"
    save_config(path, original)
    result = load_config(path)
    assert result.issues == []
    assert result.config == original


def test_database_paths_relative_to_config(tmp_path: Path) -> None:
    path = tmp_path / "bench.bmcfg"
    save_config(path, full_config(tmp_path))
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["networks"][0]["databases"] == ["db/body.dbc", outside_db(tmp_path)]
    assert stored["schema_version"] == 2


def test_newer_schema_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "x.bmcfg"
    path.write_text('{"schema_version": 3}', encoding="utf-8")
    with pytest.raises(ConfigError, match="schema_version"):
        load_config(path)


def test_missing_fields_take_defaults(tmp_path: Path) -> None:
    path = tmp_path / "x.bmcfg"
    path.write_text(
        '{"schema_version": 2, "networks": [{"id": 1, "name": "L", "kind": "LIN"}]}',
        encoding="utf-8",
    )
    net = load_config(path).config.networks[0]
    assert net.params == LinParams()
    assert (net.channel, net.databases, net.enabled) == (None, (), True)


def test_bad_value_names_the_field(tmp_path: Path) -> None:
    path = tmp_path / "x.bmcfg"
    path.write_text(
        '{"schema_version": 2, "networks": [{"id": 1, "name": "C", "kind": "CAN",'
        ' "params": {"bitrate": 3}}]}',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match=r"networks\[0\]\.params"):
        load_config(path)


def test_v1_project_becomes_one_lin_network(tmp_path: Path) -> None:
    ldf = tmp_path / "demo.ldf"
    path = tmp_path / "old.json"
    save_project(
        path,
        ProjectConfig(
            backend="vector",
            channel="57:0:1",
            role=Role.SLAVE,
            baudrate=9600,
            ldf_path=str(ldf),
            simulated_nodes=("Seat",),
            responses=(ResponseConfig(0x10, b"\xaa"),),
        ),
    )
    config = load_config(path).config
    (net,) = config.networks
    assert (net.id, net.name, net.kind) == (1, "LIN1", BusKind.LIN)
    assert net.channel == ChannelRef("vector", "57:0:1")
    assert net.params == LinParams(Role.SLAVE, 9600, LinVersion.V2_1)
    assert net.databases == (str(ldf),)
    assert config.lin_state[1].responses == (ResponseConfig(0x10, b"\xaa"),)
    assert config.lin_state[1].simulated_nodes == ("Seat",)


def test_load_reports_duplicate_channel_without_raising(tmp_path: Path) -> None:
    ref = {"backend": "vector", "channel_id": "1:0:0"}
    path = tmp_path / "x.bmcfg"
    path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "networks": [
                    {"id": 1, "name": "A", "kind": "LIN", "channel": ref},
                    {"id": 2, "name": "B", "kind": "LIN", "channel": ref},
                ],
            }
        ),
        encoding="utf-8",
    )
    result = load_config(path)
    assert len(result.config.networks) == 2
    assert [i.field for i in result.issues] == ["channel"]


def test_not_json_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "x.bmcfg"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(path)


def test_brs_without_fd_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "bad.bmcfg"
    path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "networks": [{"id": 1, "name": "CAN1", "kind": "CAN"}],
                "can_send": {"1": [{"can_id": 16, "brs": True, "data": "0011"}]},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="brs"):
        load_config(path)
